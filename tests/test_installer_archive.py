"""Inert newc fixtures only. No device nodes are created and nothing is mounted."""

import gzip
from hashlib import sha256
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
api = runpy.run_path(str(SCRIPTS / "installer-archive.py"))
cpio = runpy.run_path(str(SCRIPTS / "bundle-system.py"))


def tools(path, extra=None):
    raw = bytearray()
    record = cpio["record"]
    record(raw, 1, 0o040755, ".", b"")
    record(raw, 2, 0o100755, "./init", b"old rescue")
    record(raw, 3, 0o040755, "dev", b"")
    start = len(raw)
    record(raw, 4, 0o020600, "dev/console", b"")
    raw[start+78:start+94] = b"0000000500000001"
    record(raw, 5, 0o120777, "bin", b"usr/bin")
    if extra:
        record(raw, 6, 0o100755, extra, b"existing")
    record(raw, 0, 0, "TRAILER!!!", b"")
    path.write_bytes(gzip.compress(raw))


def contents(path):
    return {name: (mode, bytes(data)) for name, mode, _, data in
            cpio["walk"](gzip.decompress(path.read_bytes())) if name != "TRAILER!!!"}


class InstallerArchives(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.stage = Path(tmp.name)
        self.tools = self.stage / "tools.gz"
        tools(self.tools)
        self.installed = api["make_installed"](self.stage, self.tools)
        self.root = self.stage / "desktop.ext4"
        with self.root.open("xb") as f:
            f.seek(1080)
            f.write(b"\x53\xef")
            f.seek(api["CHUNK"] * 2 + 17)
            f.write(b"last bytes")
        self.files = {name: self.stage / name for name in ("BOOTAA64.EFI", "SGL.EFI", "YOGA.DTB")}
        for name, path in self.files.items():
            path.write_bytes(name.encode())
        self.files.update({"INITRD.GZ": self.installed, "system.ext4": self.root})
        # A test-only PID 1 lets this fixture run independently of installer development.
        (self.stage / "installer-init").write_bytes(b"#!/bin/sh\nexit 1\n")

    def installer(self, vm=False):
        with patch.dict(api["build"].__globals__, SCRIPTS=self.stage), \
             patch.object(Path, "read_bytes", side_effect=AssertionError("unbounded read")):
            return api["make_installer"](self.stage, self.tools, self.root, self.files["SGL.EFI"],
                                         self.files["BOOTAA64.EFI"], self.files["YOGA.DTB"],
                                         self.installed, vm=vm)

    def test_preservation_and_manifest(self):
        before = api["scan"](self.tools)
        del before["init"]
        after = api["scan"](self.installed)
        del after["init"]
        self.assertEqual(after, before)
        self.assertEqual(contents(self.installed)["init"], (0o100755, (SCRIPTS / "disk-init").read_bytes()))
        for vm, label in ((True, b"vm\n"), (False, b"yoga\n")):
            path = self.installer(vm)
            self.assertEqual(path.name, ("vm-" if vm else "") + "installer.cpio.gz")
            actual = api["scan"](path)
            self.assertEqual({name: actual[name] for name in before}, before)
            entries = contents(path)
            self.assertEqual(entries["init"], (0o100755, b"#!/bin/sh\nexit 1\n"))
            self.assertEqual(entries["install-mode"][1], label)
            self.assertEqual(entries["fs-block-size"][1], b"1024\n")
            sums = ""
            for name, source in self.files.items():
                data = source.read_bytes()
                self.assertEqual(entries["payload/" + name], (0o100400, data))
                sums += f"{sha256(data).hexdigest()}  {name}\n"
            self.assertEqual(entries["payload/SHA256.TXT"][1], sums.encode())
            with self.assertRaisesRegex(ValueError, "already exists"):
                self.installer(vm)

    def test_conflicts_and_truncation(self):
        for entry in ("init", "/init", "./payload/x", "install-mode", "../x", "dev/console"):
            tools(self.tools, entry)
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                self.installer()
        tools(self.tools)
        self.tools.write_bytes(self.tools.read_bytes()[:-4])
        with self.assertRaises(EOFError):
            self.installer()
        self.assertFalse((self.stage / "installer.cpio.gz").exists())

    def test_reject_symlink_source(self):
        link = self.files["YOGA.DTB"]
        original = link.rename(self.stage / "other.dtb")
        try:
            link.symlink_to(original)
        except OSError:
            self.skipTest("host disallows creating symlinks")
        with self.assertRaisesRegex(ValueError, "regular file"):
            self.installer()


if __name__ == "__main__":
    unittest.main()
