from pathlib import Path
import re
import unittest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


class ResizeFix(unittest.TestCase):
    def test_filesystem_check_between_resize_and_mount(self):
        for name in ("luks-installer", "installer-init"):
            code = [s.strip() for s in (SCRIPTS / name).read_text().splitlines()
                    if s.strip() and not s.strip().startswith("#")]
            at = code.index('resize2fs "$target" || return 1')
            self.assertEqual(code[at + 1], 'e2fsck -fp "$target" || [ "$?" = 1 ] || return 1')
            self.assertTrue(re.search(r"mount -t ext4", code[at + 2]))


if __name__ == "__main__":
    unittest.main()
