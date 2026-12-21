"""Test the two kernel policies independently of make and the Linux source tree."""
from pathlib import Path
import runpy
import unittest


build = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/build-v1"))
cfg = build["CFG"]
validate = build["validate_config"]
required = (cfg / "required-builtins.txt").read_text().split()
disabled = (cfg / "disabled-symbols.txt").read_text().split()
fragment = (cfg / "yoga83qr.cfg").read_text()
line = build["settings"](fragment)["CONFIG_CMDLINE"]
board = "".join(key + "=y\n" for key in required) + "CONFIG_CMDLINE=" + line + "\n"


class ConfigTests(unittest.TestCase):
    def test_contract(self):
        self.assertTrue(set(required).isdisjoint(disabled))
        for key in ("CONFIG_BLK_DEV_NVME", "CONFIG_NVME_CORE", "CONFIG_USB_STORAGE",
                    "CONFIG_PCI", "CONFIG_MODULES", "CONFIG_EFIVAR_FS"):
            self.assertIn(key, disabled)
        for arg in ("dtb=/YOGA.DTB", "initrd=/INITRD.GZ", "rdinit=/init", "console=tty0"):
            self.assertIn(arg, line.strip('"').split())
        self.assertNotIn("sgl_virt_smoke", line)
        validate(board)

    def test_missing_builtins(self):
        for item in required:
            with self.subTest(item=item), self.assertRaises(ValueError):
                validate(board.replace(item + "=y", item + "=m"))

    def test_disallowed_features(self):
        for item in disabled:
            with self.subTest(item=item), self.assertRaises(ValueError):
                validate(board + item + "=y\n")

    def test_virt_is_distinct(self):
        virt = board.replace(line, '""').replace("CONFIG_CMDLINE_FORCE=y", "")
        virt += "CONFIG_SERIAL_AMBA_PL011=y\nCONFIG_SERIAL_AMBA_PL011_CONSOLE=y\n"
        validate(virt, True)
        with self.assertRaises(ValueError):
            validate(virt)
        with self.assertRaises(ValueError):
            validate(board, True)


if __name__ == "__main__":
    unittest.main()
