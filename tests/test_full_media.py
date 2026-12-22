"""Exercise full installer profile separation using small regular files."""
import gzip
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
full = runpy.run_path(str(HERE.parent / "scripts/build-full.py"))
iso, arc, sha = full["iso"], full["arc"], full["sha"]
kernel = runpy.run_path(str(HERE / "test_full_kernel.py"))


class WholeMedia(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name)
        self.tools = root / "tools.gz"
        self.early = {iso["WIFI_BOARD"]: b"board placeholder"}
        with gzip.open(self.tools, "wb") as out:
            records = {}
            for name, data in {"init": b"tools", "sgl-full-v17": b"full-v17\n", **self.early}.items():
                arc["append"](out, records, name, 0o100755, data)
            arc["append"](out, records, "TRAILER!!!", 0, b"")
        self.installed = arc["make_installed"](root, self.tools)
        self.system, self.loader, self.linux, self.board = (root / n for n in (
            "system.ext4", "BOOTAA64.EFI", "Image", "YOGA.DTB"))
        self.loader.write_bytes(b"loader")
        self.board.write_bytes(b"board")
        self.linux.write_bytes(kernel["fixture"]["image"](kernel["CONFIG"]))
        system = bytearray(4096)
        system[1048] = 2
        system[1080:1082] = b"\x53\xef"
        self.system.write_bytes(system)
        self.payload = {"BOOTAA64.EFI": self.loader, "SGL.EFI": self.linux, "YOGA.DTB": self.board,
                        "INITRD.GZ": self.installed, "system.ext4": self.system}
        self.hw = self.installer(False)
        self.vm = self.installer(True)

    def installer(self, vm):
        return arc["make_installer"](self.root, self.tools, self.system, self.linux, self.loader,
                                     self.board, self.installed, vm=vm)

    def test_archive_roles(self):
        verify = full["confirm_archive"]
        verify(self.installed, self.early, "disk")
        verify(self.hw, self.early, "yoga", self.payload)
        for path, profile in ((self.vm, "yoga"), (self.hw, "vm"), (self.vm, "disk"),
                              (self.installed, "yoga"), (self.vm, "vm")):
            with self.assertRaises(ValueError):
                verify(path, self.early, profile, self.payload if profile != "disk" else None)
        self.system.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            verify(self.hw, self.early, "yoga", self.payload)

    def test_full_rejects_unattended_guest_and_mixed_payload(self):
        def files(initrd):
            data = [self.loader.read_bytes(), self.linux.read_bytes(), self.board.read_bytes(), initrd]
            entries = dict(zip(iso["media"]["NAMES"], data))
            entries["SHA256.TXT"] = "".join(f"{sha(v)}  {k}\n" for k, v in entries.items()).encode()
            return entries

        original = runpy.run_path
        def fake(path, *args, **kwargs):
            obj = original(path, *args, **kwargs)
            if str(path).endswith("full-kernel.py"):
                obj["DTB_SHA"] = sha(b"board")
            return obj

        with patch.dict(iso["check_full"].__globals__, WIFI_LOADER_SHA=sha(b"loader")), \
                patch.object(runpy, "run_path", fake):
            iso["check_full"](files(self.hw.read_bytes()))
            with self.assertRaisesRegex(ValueError, "install-mode"):
                iso["check_full"](files(self.vm.read_bytes()))
            self.board.write_bytes(b"new board")
            with self.assertRaises(ValueError):
                iso["check_full"](files(self.hw.read_bytes()))
        self.assertIn(b"erases every partition", iso["FULL_INFO"])
        self.assertNotEqual(iso["METADATA"]["full"][0], iso["METADATA"]["wifi"][0])


if __name__ == "__main__":
    unittest.main()
