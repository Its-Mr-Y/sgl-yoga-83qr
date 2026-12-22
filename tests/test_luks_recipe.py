"""Offline checks for the LUKS2 tools profile. No cryptsetup or device calls."""
import os
from pathlib import Path
import re
import runpy
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
IMAGES = ROOT / "meta-sgl-lenovo-glymur/recipes-core/images"
PROFILE = (ROOT / "kas/yoga-83qr-luks.yml").read_text()
RECIPE = (IMAGES / "sgl-yoga-luks.bb").read_text()
hooks = runpy.run_path(str(ROOT / "tests/test_install_profiles.py"))


class LuksRecipeTests(unittest.TestCase):
    def test_tools_are_separate(self):
        self.assertIn("    - kas/yoga-83qr-wifi.yml", PROFILE)
        self.assertIn("target:\n  - sgl-yoga-luks\n\n", PROFILE)
        self.assertIn("require recipes-core/images/sgl-yoga-installer.bb", RECIPE)
        self.assertIn('PACKAGE_INSTALL:append = " cryptsetup libdevmapper"', RECIPE)
        self.assertIn('IMAGE_FSTYPES = "cpio.gz"', (IMAGES / "sgl-yoga-initramfs.bb").read_text())
        self.assertNotIn("IMAGE_FSTYPES", RECIPE)
        self.assertNotIn("cryptsetup", hooks["INSTALLER"])

    def test_standalone_luks2(self):
        options = re.search(r'PACKAGECONFIG:pn-cryptsetup = "([^"]+)"', PROFILE).group(1).split()
        for option in ("cryptsetup", "luks2", "internal-argon2", "openssl", "blkid"):
            self.assertIn(option, options)
        self.assertTrue(set(options).isdisjoint({"kernel", "kernel_crypto", "udev", "ssh-token"}))
        for recipe in ("cryptsetup", "lvm2"):
            self.assertIn(f'PACKAGECONFIG:remove:pn-{recipe} = "udev"', PROFILE)
        self.assertIn('LUKS2_PBKDF:pn-cryptsetup = "argon2id"', PROFILE)

    def test_missing_runtime_components(self):
        if os.name == "nt":
            # Windows chmod ignores the Unix executable bits on the fake tools.
            original = Path.stat
            def executable(path, *args, **kwargs):
                result = original(path, *args, **kwargs)
                return os.stat_result((result.st_mode | 0o111, *result[1:]))
            self.enterContext(patch.object(Path, "stat", executable))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tools = ("sbin/cryptsetup", "sbin/dmsetup", "bin/setsid", "bin/cttyhack",
                     "bin/stty", "bin/tty", "bin/mknod", "bin/login", "bin/passwd")
            libs = ("cryptsetup", "devmapper", "crypto", "json-c", "uuid", "blkid", "popt")
            files = ["usr/" + name for name in tools]
            files.extend(f"usr/lib/lib{name}.so.1" for name in libs)
            for name in files:
                hooks["fixture"](root, name)
            hooks["run_hook"](RECIPE, root)
            for name in files:
                with self.subTest(name=name):
                    (root / name).unlink()
                    with self.assertRaises((FileNotFoundError, ValueError)):
                        hooks["run_hook"](RECIPE, root)
                    hooks["fixture"](root, name)


if __name__ == "__main__":
    unittest.main()
