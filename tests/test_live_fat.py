"""Offline checks of the live FAT repacker. Never open physical devices."""
import gzip
from pathlib import Path
import runpy
import struct
import unittest


ROOT = Path(__file__).resolve().parents[1]
fat = runpy.run_path(str(ROOT / "scripts/live-fat.py"))
src = ROOT / "work/installer-pcie5dt1/SGL-83QR-v1.3.1-Xfce-installer.img"
rebuild = fat["rebuild"]
ssd = fat["ssd"]


def disabled_tree(data):
    positions = {}
    ssd["audit"]["nodes"](data, positions)
    tree = bytearray(data)
    offsets = [positions[path, "status"] for path in (ssd["SSD"], ssd["PHY"])]
    for pos in sorted(offsets, reverse=True):
        struct.pack_into(">I", tree, pos - 8, 9)
        tree[pos:pos+8] = b"disabled\0\0\0\0"
    for pos in (4, 12, 36):
        struct.pack_into(">I", tree, pos, struct.unpack_from(">I", data, pos)[0]+8)
    return bytes(tree)


class LiveFAT(unittest.TestCase):
    def test_wrong_input(self):
        with self.assertRaisesRegex(ValueError, "v1.3.1"):
            rebuild(b"unrelated", b"", b"")

    @unittest.skipUnless(src.is_file(), "Optional archived installer unavailable")
    def test_live_only_and_contiguous_tail(self):
        raw = src.read_bytes()
        files = ssd["files"](raw)
        tree = disabled_tree(files["YOGA.DTB"])
        with self.assertRaisesRegex(ValueError, "PCIe"):
            rebuild(raw, files["YOGA.DTB"], files["INITRD.GZ"])
        with self.assertRaisesRegex(ValueError, "gzip"):
            rebuild(raw, tree, b"invalid")
        # A smaller stream exercises tail clearing and both FSInfo counts.
        ram = gzip.compress(bytes(range(256))*500, compresslevel=1, mtime=0)
        disk = rebuild(raw, tree, ram)
        self.assertEqual(len(disk), len(raw))
        self.assertEqual(fat["digest"](raw), fat["BASE"])
        new = ssd["files"](disk)
        for key in ("EFI/BOOT/BOOTAA64.EFI", "SGL.EFI"):
            self.assertTrue(new[key] == files[key], key)
        self.assertTrue(new["YOGA.DTB"] == tree)
        self.assertTrue(new["INITRD.GZ"] == ram)
        self.assertTrue(new["SHA256.TXT"] == "".join(
            f"{fat['digest'](new[name])}  {name}\n" for name in fat["media"]["NAMES"]).encode())

        sector = fat["media"]["OFFSET"]
        primary = disk[sector+512:sector+1024]
        self.assertEqual(primary, disk[sector+7*512:sector+8*512])
        free, hint = struct.unpack_from("<II", primary, 488)
        self.assertEqual(free + hint, 250014)
        self.assertEqual(hint, 54819 + sum((len(new[name])+511)//512
                                           for name in ("YOGA.DTB", "INITRD.GZ", "SHA256.TXT")))
        start = sector + 32 * 512
        length = 1954 * 512
        self.assertTrue(disk[start:start+length] == disk[start+length:start+2*length])
        self.assertFalse(any(disk[start+4*hint:start+length]))
        tail = (3940 + hint - 2) * 512 + sector
        self.assertEqual(disk.count(0, tail), len(disk)-tail)


if __name__ == "__main__":
    unittest.main()
