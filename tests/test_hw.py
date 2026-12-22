"""Hardware kernel profile and derived boot files. No kernel, firmware or devices needed."""
import gzip
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
kernel = runpy.run_path(str(SCRIPTS / "hw-kernel.py"))
boot = runpy.run_path(str(SCRIPTS / "hw-boot.py"))
BASE = 'CONFIG_PCI=y\nCONFIG_CMDLINE_FORCE=y\nCONFIG_CMDLINE="x"\n'


def config(*extra):
    return BASE + "".join(f"CONFIG_{k}=y\n" for k in (*kernel["ADD"], *kernel["SELECTED"], *extra))


class Kernel(unittest.TestCase):
    def test_profile(self):
        check = kernel["validate"]
        check(config(), BASE)
        check(config(*kernel["VM"]).replace("CONFIG_CMDLINE_FORCE=y\n", ""), BASE, True)
        for bad in (config("ATA"), config("USB_GADGET"), config("MODULES"), config("VIRTIO_BLK"),
                    config() + "CONFIG_X=m\n", config().replace('"x"', '"y"'),
                    config().replace("CONFIG_PCI=y\n", ""), config().replace("CONFIG_USB_STORAGE=y\n", "")):
            with self.assertRaises(ValueError):
                check(bad, BASE)


class Boot(unittest.TestCase):
    def test_appended_files_win(self):
        first = gzip.compress(boot["cpio"]([("init", 0o100755, b"old"), ("keep", 0o100644, b"k")]), mtime=0)
        joined = boot["append"](first, [("init", 0o100755, b"new")])
        self.assertTrue(joined.startswith(first))
        second = joined[len(first) + -len(first) % 4:]
        with tempfile.TemporaryDirectory() as tmp:
            for part in (first, second):
                sp.run(["cpio", "-idmu", "--quiet"], cwd=tmp, input=gzip.decompress(part), check=True,
                       stderr=sp.DEVNULL)
            self.assertEqual((Path(tmp) / "init").read_bytes(), b"new")
            self.assertEqual((Path(tmp) / "keep").read_bytes(), b"k")

    def test_wrong_input_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "f"
            path.write_bytes(b"x")
            with self.assertRaises(ValueError):
                boot["pinned"](path, "0" * 64)


if __name__ == "__main__":
    unittest.main()
