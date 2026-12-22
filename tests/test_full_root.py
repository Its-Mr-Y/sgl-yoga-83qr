"""Offline tests for the full desktop. No real firmware, disks or network."""
import gzip
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch


f = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/full-root.py"))
WANT, UNIT, RADIO, REGDB = (f[k] for k in ("WANT", "UNIT", "RADIO", "REGDB"))
FW = {k: k.encode() for k in RADIO}
EARLY = {**FW, **{k: b"regulatory" for k in REGDB}}


def tree():
    files = {k: b"fixture" for k in f["wifi"]["REQUIRED"] - {f["COMMAND"], WANT}}
    files.update({k: EARLY[k] for k in REGDB})
    files["etc/fstab"] = b"/dev/root / ext4 defaults,rw 0 1\n"
    files["etc/lxdm/lxdm.conf"] = b"session=/usr/bin/startxfce4\n"
    result = {"lib": (0o120777, 0, 0, b"usr/lib")}
    for name in list(files) + [WANT]:
        parts = name.split("/")
        for end in range(1, len(parts)):
            result["/".join(parts[:end])] = (0o40755, 0, 0, b"")
        if name in files:
            result[name] = (0o100644, 0, 0, files[name])
    return result


def tools(path, wrong=False):
    records = {}
    with gzip.open(path, "xb") as out:
        add = f["arc"]["append"]
        add(out, records, "init", 0o100755, b"#!/bin/sh\nexit 1\n")
        add(out, records, "lib", 0o120777, b"usr/lib")
        if wrong:
            add(out, records, "usr", 0o120777, b"elsewhere")
        add(out, records, "TRAILER!!!", 0, b"")
        out.write(bytes(-out.tell() % 512))
    return path


class FullRootTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.deploy = self.work / "build/tmp-glibc/deploy/images/yoga-83qr"
        self.deploy.mkdir(parents=True)
        self.tar = self.work / "wifi.tar.gz"
        self.alias = self.deploy / (f["IMAGE"] + ".tar.gz")
        self.image = self.deploy / (f["IMAGE"] + ".ext4")

    def test_requires_paired_deployment(self):
        self.tar.write_bytes(b"verified")
        self.alias.write_bytes(self.tar.read_bytes())
        sb = bytearray(4096)
        sb[1028] = 1
        sb[1048] = 2
        sb[1080:1082] = b"\x53\xef"
        self.image.write_bytes(sb)
        self.assertEqual(f["deployment"](self.work, self.tar), self.image)
        self.alias.write_bytes(b"stale")
        with self.assertRaisesRegex(ValueError, "differs"):
            f["deployment"](self.work, self.tar)
        self.alias.write_bytes(self.tar.read_bytes())
        self.image.write_bytes(bytes(4096))
        with self.assertRaisesRegex(ValueError, "4 KiB"):
            f["deployment"](self.work, self.tar)

    @unittest.skipIf(os.name == "nt", "Windows may restrict symlink creation")
    def test_reject_wrong_revision_or_outside_deploy(self):
        self.tar.write_bytes(b"verified")
        self.alias.write_bytes(b"verified")
        other = self.deploy / (f["IMAGE"] + "-other.ext4")
        other.write_bytes(bytes(4096))
        self.image.symlink_to(other.name)
        with self.assertRaisesRegex(ValueError, "names do not match"):
            f["deployment"](self.work, self.tar)
        self.image.unlink()
        self.image.symlink_to(self.tar)
        with self.assertRaisesRegex(ValueError, "deployment path"):
            f["deployment"](self.work, self.tar)

    def test_no_live_changes_and_preserve_service(self):
        source = tree()
        source[WANT] = (0o120777, 0, 0, ("../../../../" + UNIT).encode())
        original = source.copy()
        added, entries, early = f["plan"](source, FW)
        self.assertTrue(RADIO <= added)
        self.assertNotIn(WANT, added)
        self.assertEqual(early, EARLY)
        self.assertEqual(entries[f["COMMAND"]][:3], (0o100755, 0, 0))
        self.assertTrue(original.items() <= source.items())

    def test_create_missing_enable_link_and_reject_wrong_link(self):
        added, entries, _ = f["plan"](tree(), FW)
        self.assertIn(WANT, added)
        self.assertEqual(entries[WANT][3], ("/" + UNIT).encode())
        source = tree()
        source[WANT] = (0o120777, 0, 0, b"/etc/fstab")
        with self.assertRaisesRegex(ValueError, "NetworkManager"):
            f["plan"](source, FW)

    def test_refuse_command_injection_and_aliases(self):
        for name in ("../name", "/tmp/image", "usr/bin\nls", "usr/bin/./test", "dir/space name"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                f["safe"](name)
        source = tree()
        source["usr/lib/firmware/ath12k"] = (0o120777, 0, 0, b"/tmp")
        with self.assertRaisesRegex(ValueError, "directory"):
            f["plan"](source, FW)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            f["plan"](tree(), {})

    def test_early_archive_bytes_and_marker(self):
        original = tools(self.work / "in.gz")
        result = self.work / "out.gz"
        f["tools_archive"](original, result, EARLY)
        expected = {**EARLY, "init": b"#!/bin/sh\nexit 1\n", "sgl-full-v17": b"full-v17\n"}
        self.assertEqual(f["read"](result.read_bytes(), set(expected)), expected)
        with self.assertRaises(FileExistsError):
            f["tools_archive"](original, result, EARLY)
        with self.assertRaisesRegex(ValueError, "parent"):
            f["tools_archive"](tools(self.work / "wrong.gz", True), self.work / "other.gz", EARLY)

    def test_debugfs_errors_and_byte_mismatch(self):
        self.image.write_bytes(b"fixture")
        failure = subprocess.CompletedProcess([], 0, b"", b"debugfs 1.47\nwrite: failed\n")
        with patch.object(subprocess, "run", return_value=failure), self.assertRaises(ValueError):
            f["debug"](self.image, "stat /lib")
        stat = b"Inode: 1  Type: regular    Mode:  0644   Flags: 0x0\nUser: 0   Group: 0   Size: 5\n"
        with patch.dict(f["verify"].__globals__, debug=lambda _, cmd: stat if "stat " in cmd else b"wrong"):
            with self.assertRaisesRegex(ValueError, "contents"):
                f["verify"](self.image, {"usr/file": (0o100644, 0, 0, b"right")})
            with self.assertRaisesRegex(ValueError, "owner"):
                f["verify"](self.image, {"usr/file": (0o100755, 0, 0, b"wrong")})

    @unittest.skipUnless(sys.platform == "linux" and all(shutil.which(name) for name in
                         ("mke2fs", "e2fsck", "debugfs")), "Requires Linux e2fsprogs")
    def test_regular_file_installation(self):
        root = self.work / "fixture"
        root.mkdir()
        for name, (mode, _, _, body) in sorted(tree().items()):
            path = root / name
            if name == "lib":
                path.symlink_to("usr/lib")
            elif mode == 0o40755:
                path.mkdir()
            else:
                path.write_bytes(body)
        with tarfile.open(self.tar, "w:gz") as out:
            out.add(root, arcname=".")
        self.alias.write_bytes(self.tar.read_bytes())
        with self.image.open("xb") as out:
            out.truncate(32 * 1024**2)
        subprocess.run(["mke2fs", "-q", "-t", "ext4", "-b", "4096", "-d", root, self.image],
                       check=True)
        before = f["digest"](self.image)
        with patch.dict(os.environ, SGL_WORK_DIR=str(self.work)), patch.dict(f["fw"], fetch=lambda _: FW):
            image, archive, early = f["build"](self.work, self.work, tools(self.work / "in.gz"))
        self.assertEqual(f["digest"](self.image), before)
        self.assertNotEqual(f["digest"](image), before)
        self.assertEqual(early, EARLY)
        self.assertEqual(f["read"](archive.read_bytes(), set(EARLY)), EARLY)


if __name__ == "__main__":
    unittest.main()
