"""Exercise only in-memory fixtures or the exact local Xfce payload."""
from collections import Counter
from pathlib import Path
import runpy
import stat
import struct
import unittest


ROOT = Path(__file__).resolve().parents[1]
ext = runpy.run_path(str(ROOT / "scripts/live-ext4.py"))
IMAGE = ROOT / "work/xfce-live/system.ext4"


class Desktop(unittest.TestCase):
    def test_only_pinned_bytes(self):
        for data in (b"", b"other root", b"not ext4", bytearray(1024)):
            with self.assertRaisesRegex(ValueError, "pinned"):
                list(ext["members"](data))

    def test_index_and_leaf(self):
        root = struct.pack("<HHHHII", 0xf30a, 1, 4, 1, 0, 0) + struct.pack("<IHH", 35, 0, 0)
        leaf = struct.pack("<HHHHI", 0xf30a, 2, 15, 0, 0)
        leaf += struct.pack("<IHHI", 0, 2, 0, 320) + struct.pack("<IHHI", 3, 1, 0, 510)
        self.assertEqual(list(ext["extents"](root.ljust(60, b"\0"), {35: leaf.ljust(4096, b"\0")}.__getitem__)),
                         [(0, 2, 320), (3, 1, 510)])
        with self.assertRaises(ValueError):
            list(ext["extents"](root.ljust(60, b"\0"), lambda _: root.ljust(4096, b"\0")))
        with self.assertRaises(ValueError):
            list(ext["extents"](leaf, None))

    def test_directory_records(self):
        record = struct.pack("<IHBB", 10, 12, 3, 1) + b"abc\0"
        trailer = struct.pack("<IHBB", 0, 4084, 0, 0) + bytes(4076)
        self.assertEqual(list(ext["children"](record + trailer)), [("abc", 10)])
        for broken in (record + trailer[:-1], record.replace(b"abc", b"a/b") + trailer, bytes(4096)):
            with self.assertRaises(ValueError):
                list(ext["children"](broken))

    def test_short_symlink_and_sparse_file(self):
        fs = object.__new__(ext["_Desktop"])
        fs.data = bytes(4096) + b"z" * 4096
        inode = bytearray(256)
        struct.pack_into("<H2xI", inode, 0, stat.S_IFLNK | 0o777, 4)
        inode[40:44] = b"file"
        self.assertEqual(fs.body(inode), b"file")
        struct.pack_into("<H2xI", inode, 0, stat.S_IFREG | 0o644, 4100)
        struct.pack_into("<I", inode, 32, ext["EXTENTS"])
        struct.pack_into("<HHHHIIHHI", inode, 40, 0xf30a, 1, 4, 0, 0, 1, 1, 0, 1)
        self.assertEqual(fs.body(inode), bytes(4096) + b"zzzz")
        struct.pack_into("<I", inode, 60, 2)
        with self.assertRaises(ValueError):
            fs.body(inode)

    @unittest.skipUnless(IMAGE.is_file(), "Optional v1.3.1 desktop not staged")
    def test_published_desktop(self):
        seen, counts, wanted = set(), Counter(), {}
        for name, mode, uid, gid, ino, body in ext["members"](IMAGE.read_bytes()):
            self.assertNotIn(name, seen)
            self.assertFalse(name.startswith("/"))
            self.assertNotIn("..", name.split("/"))
            if "/" in name:
                self.assertIn(name.rpartition("/")[0], seen)
            seen.add(name)
            counts[stat.S_IFMT(mode)] += 1
            if name in ("sbin", "usr/sbin/init", "usr/lib/os-release"):
                wanted[name] = body
        self.assertNotIn("lost+found", seen)
        self.assertEqual(wanted["sbin"], b"usr/sbin")
        self.assertEqual(wanted["usr/sbin/init"], b"../lib/systemd/systemd")
        self.assertIn(b"ID=sgl", wanted["usr/lib/os-release"].splitlines())
        self.assertTrue({"usr/bin/xfce4-session", "usr/bin/startxfce4", "etc/lxdm/lxdm.conf"} <= seen)
        self.assertEqual(set(counts), {stat.S_IFLNK, stat.S_IFREG, stat.S_IFDIR})


if __name__ == "__main__":
    unittest.main()
