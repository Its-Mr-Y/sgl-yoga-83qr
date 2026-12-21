"""Offline contracts for the optional SGL ext4 system test. No mounts or VMs."""
from pathlib import Path
import os
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
RECIPES = ROOT / "meta-sgl-lenovo-glymur/recipes-core"
IMAGE = (RECIPES / "images/sgl-yoga-system.bb").read_text()
PROBE = RECIPES / "sgl-system-check/files/sgl-system-check"
SCRIPT = PROBE.read_text()


class SystemTests(unittest.TestCase):
    def test_system_only(self):
        profile = (ROOT / "kas/yoga-83qr-system.yml").read_text()
        self.assertIn("    - kas/yoga-83qr.yml", profile)
        self.assertIn("target:\n  - sgl-yoga-system\n", profile)
        self.assertIn('MACHINE_FEATURES:remove = "efi"', profile)
        self.assertIn('PACKAGECONFIG:remove:pn-systemd = "networkd resolved nss-resolve timesyncd"', profile)
        self.assertNotIn("sgl-yoga-system", (ROOT / "kas/yoga-83qr.yml").read_text())
        self.assertIn("require recipes-core/images/core-image-minimal.bb", IMAGE)
        self.assertIn('IMAGE_FSTYPES = "ext4"', IMAGE)
        self.assertIn('IMAGE_NAME_SUFFIX = ""', IMAGE)
        self.assertIn('IMAGE_FEATURES = "read-only-rootfs"', IMAGE)
        self.assertIn('NO_RECOMMENDATIONS = "1"', IMAGE)
        self.assertIn('USE_DEPMOD = "0"', IMAGE)
        self.assertNotIn("debug-tweaks", IMAGE + profile)
        self.assertNotIn("empty-root-password", IMAGE + profile)
        self.assertIn("sgl-system-check", IMAGE)
        body = IMAGE.split("python sgl_system_check_rootfs() {\n", 1)[1].rsplit("\n}", 1)[0]
        compile(textwrap.dedent(body), "<image rootfs hook>", "exec")

    def test_vm_contract(self):
        package = (PROBE.parents[1] / "sgl-system-check_1.0.bb").read_text()
        self.assertIn("install -m 0755", package)
        self.assertIn("/sgl-system-check", package)
        self.assertNotIn("/sbin/init", package)
        for gate in ('[ "$$" -eq 1 ]', "sgl_virt_system", "linux,dummy-virt",
                     "check_root || fail", "rootflags=noload", "ID=sgl", "-x /sbin/init"):
            self.assertLess(SCRIPT.index(gate), SCRIPT.index("SGL-83QR: SYSTEM-ROOT-PASS"))
        self.assertEqual(SCRIPT.count("SGL-83QR: SYSTEM-ROOT-PASS"), 1)
        self.assertNotIn("remount", SCRIPT)
        self.assertNotIn("exec /bin/sh", SCRIPT)

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_mountinfo(self):
        subprocess.run(["sh", "-n", PROBE], check=True)
        # Exercise only check_root on synthetic sysfs and procfs text.
        helper = SCRIPT[SCRIPT.index("check_root()"):SCRIPT.index("\nsys=/sys")]
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            block = base / "class/block/vda"
            block.mkdir(parents=True)
            (base / "self").mkdir()
            (block / "dev").write_text("253:0\n")
            for ro, dev, opts, kind, expected in [
                    (1, "253:0", "ro,relatime", "ext4", 0),
                    (0, "253:0", "ro", "ext4", 1),
                    (1, "253:1", "ro", "ext4", 1),
                    (1, "253:0", "rw,relatime", "ext4", 1),
                    (1, "253:0", "ro", "tmpfs", 1)]:
                with self.subTest(ro=ro, dev=dev, opts=opts, kind=kind):
                    (block / "ro").write_text(f"{ro}\n")
                    (base / "self/mountinfo").write_text(
                        f"19 1 {dev} / / {opts} shared:1 - {kind} /dev/root ro\n")
                    snippet = 'sys="$1"\nproc="$1"\n' + helper + "\ncheck_root\n"
                    result = subprocess.run(["sh", "-c", snippet, "fixture", td])
                    self.assertEqual(result.returncode, expected)


if __name__ == "__main__":
    unittest.main()
