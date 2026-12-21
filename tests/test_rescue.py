"""Check the opt-in rescue target without booting it or reading real devices."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RECIPES = ROOT / "meta-sgl-lenovo-glymur" / "recipes-core"
INIT = RECIPES / "sgl-yoga-rescue-init" / "files" / "init"
SCRIPT = INIT.read_text(encoding="utf-8")
COLUMNS = "NAME,TYPE,TRAN,SIZE,LOG-SEC,PHY-SEC,RM,HOTPLUG,RO,MOUNTPOINTS,FSTYPE,PTTYPE,PKNAME"


class RescueTests(unittest.TestCase):
    def test_profile_is_opt_in(self):
        profile = (ROOT / "kas/yoga-83qr-rescue.yml").read_text()
        self.assertIn("    - kas/yoga-83qr.yml", profile)
        self.assertIn("target:\n  - sgl-yoga-rescue\n", profile)
        self.assertNotIn("sgl-yoga-rescue", (ROOT / "kas/yoga-83qr.yml").read_text())
        recipe = (RECIPES / "images/sgl-yoga-rescue.bb").read_text()
        self.assertIn("require recipes-core/images/sgl-yoga-initramfs.bb", recipe)
        self.assertIn('PACKAGE_INSTALL:remove = "sgl-yoga-init"', recipe)
        self.assertIn('PACKAGE_INSTALL:append = " sgl-yoga-rescue-init"', recipe)
        self.assertIn("grep -q '^root::'", recipe)
        package = (INIT.parents[1] / "sgl-yoga-rescue-init_1.0.bb").read_text()
        self.assertIn("busybox util-linux-lsblk util-linux-findmnt", package)

    def test_console_contract(self):
        self.assertEqual(re.findall(r"^ +mount (.*)$", SCRIPT, re.M), [
            "-t devtmpfs devtmpfs /dev || stop_now",
            "-t proc -o ro,nosuid,nodev,noexec proc /proc || stop_now",
            "-t sysfs -o ro,nosuid,nodev,noexec sysfs /sys || stop_now",
        ])
        self.assertIn("--output " + COLUMNS, SCRIPT)
        self.assertIn("SGL-83QR: RESCUE-USERSPACE-PASS", SCRIPT)
        self.assertIn("SGL-83QR: VIRT-USERSPACE-PASS", SCRIPT)
        self.assertIn("(sleep 180; stop_now) &", SCRIPT)
        self.assertNotRegex(SCRIPT, r"(?m)^\s*(?:eval|sh|login|mkfs|dd|fdisk|parted|udhcpc)\b")

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_mock_sysfs(self):
        subprocess.run(["sh", "-n", INIT], check=True)
        # Test only read-only helpers. Neither PID 1 nor its shutdown handler
        # is ever evaluated, and the host's lsblk is never called.
        helpers = SCRIPT[SCRIPT.index("has_compatible()"):SCRIPT.index("hardware()")]
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            dt = base / "firmware/devicetree/base"
            (dt / "cpus").mkdir(parents=True)
            (base / "block").mkdir()
            for n in range(12):
                (dt / "cpus" / f"cpu@{n}").mkdir()
            compatible = dt / "compatible"
            compatible.write_bytes(b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0")
            model = base / "class/dmi/id/product_name"
            model.parent.mkdir(parents=True)
            model.write_text("83QR\n")

            def check(cmd):
                snippet = 'sys="$1"\nlsblk() { echo "MOCK $*"; }\n' + helpers + cmd
                return subprocess.run(["sh", "-c", snippet, "fixture", td],
                                      capture_output=True, text=True)

            self.assertEqual(check("check_yoga").returncode, 0)
            model.write_text("unknown\n")
            self.assertNotEqual(check("check_yoga").returncode, 0)
            model.unlink()
            compatible.write_bytes(b"lenovo,yoga-slim7x-gen11\0qcom,glymur\0")
            self.assertNotEqual(check("check_yoga").returncode, 0)
            compatible.write_bytes(b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0")
            (dt / "cpus/cpu@12").mkdir()
            self.assertNotEqual(check("check_yoga").returncode, 0)
            self.assertIn("MOCK --json --bytes --tree --exclude 1,7 --output " + COLUMNS,
                          check("inventory").stdout)
            for name in ("nvme0n1", "sda", "mmcblk0", "dm-0", "loop0"):
                with self.subTest(name=name):
                    device = base / "block" / name
                    device.mkdir()
                    result = check("inventory")
                    self.assertNotEqual(result.returncode, 0)
                    self.assertNotIn("MOCK", result.stdout)
                    device.rmdir()


if __name__ == "__main__":
    unittest.main()
