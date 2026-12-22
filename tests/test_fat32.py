"""Check the pure-Python FAT32 directory entries used for the installer's ESP."""
from pathlib import Path
import runpy
import unittest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
fat32 = runpy.run_path(str(SCRIPTS / "fat32.py"))


class Fat32(unittest.TestCase):
    def test_directory_entry(self):
        e = fat32["entry"]("BOOTAA64.EFI", 32, 0x12345, 7)
        self.assertEqual((len(e), e[:11]), (32, b"BOOTAA64EFI"))
        self.assertEqual((e[20:22], e[26:28], e[28:]), (b"\1\0", b"\x45\x23", b"\7\0\0\0"))
        with self.assertRaises(ValueError):
            fat32["entry"]("TOOLONGNAME.EFI", 32, 2, 0)


if __name__ == "__main__":
    unittest.main()
