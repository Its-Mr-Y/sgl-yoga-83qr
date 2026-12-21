"""Offline negative checks. No real drives, privileged calls or network."""
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
INIT = ROOT / "scripts/installer-init"
SCRIPT = INIT.read_text()
builder = runpy.run_path(str(ROOT / "scripts/build-installer.py"))
iso = runpy.run_path(str(ROOT / "scripts/make-v12-iso.py"))


class InstallerTests(unittest.TestCase):
    def test_hardware_and_vm_separate(self):
        self.assertIn("VIRTIO_BLK", builder["VM"])
        for key in ("DRM_VIRTIO_GPU", "VFAT_FS", "VIRTIO_INPUT", "EFI_PARTITION", "EXT4_FS"):
            self.assertIn(key, builder["VM"])
        self.assertNotIn("BLK_DEV_RAM", builder["VM"])
        self.assertNotIn("BLK_DEV_NVME", builder["VM"])
        self.assertIn("BLK_DEV_NVME", builder["hw"]["BUILTINS"])
        self.assertIn("systemd.unit=graphical.target", builder["hw"]["INSTALL_CMD"])
        self.assertNotIn("sgl_virt", builder["hw"]["INSTALL_CMD"])
        self.assertIn("sgl_virt_install", SCRIPT)
        self.assertNotIn("eval ", SCRIPT)
        body = SCRIPT[SCRIPT.index("main() {"):]
        checks = ["board || fail", "verify_payload || fail", "until select_disk",
                  "authorize || fail", "writing=yes", "partition || fail", "install_system || fail"]
        self.assertEqual(sorted(map(body.index, checks)), list(map(body.index, checks)))
        self.assertIn("yoga) consent || return 1", SCRIPT)
        self.assertIn('check_partitions || return 1\n    mkfs.vfat', SCRIPT)

    def test_fail_closed_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "installer-test"
            stage.mkdir()
            with self.assertRaisesRegex(ValueError, "test groups"):
                builder["publish"](stage, Path(tmp), {"tests": {"efi": "pass"}}, [])
            with self.assertRaisesRegex(ValueError, "Unexpected files"):
                builder["publish"](stage, Path(tmp), {"tests": {
                    "vm-install-and-login": "pass", "efi": "pass"}}, [stage / "private.raw"])

    def test_metadata_distinguishes_risk(self):
        self.assertIn(b"permanently erases", iso["INSTALL_INFO"])
        self.assertNotIn(b"permanently erases", iso["INFO"])
        self.assertIn(b"SGL_INSTALL_13", iso["iso9660"](50000, {}, True)[:128])
        self.assertNotIn(b"SGL_INSTALL_13", iso["iso9660"](50000, {})[:128])

    def test_desktop(self):
        bb = (ROOT / "meta-sgl-lenovo-glymur/recipes-core/images/sgl-yoga-desktop.bb").read_text()
        for name in ("xfce4-session", "xfce4-terminal", "xfwm4", "lxdm", "graphical.target"):
            self.assertIn(name, bb)
        self.assertNotIn("debug-tweaks", bb)
        self.assertIn("packagegroup-xfce-base", bb)
        self.assertIn("NO_RECOMMENDATIONS", (ROOT / "meta-sgl-lenovo-glymur/recipes-core/images/sgl-yoga-disk.bb").read_text())


@unittest.skipUnless(os.name == "posix", "Requires POSIX shell")
class InertFixtures(unittest.TestCase):
    def test_cancel_and_confirm(self):
        sp.run(["sh", "-n", INIT], check=True)
        text = SCRIPT[SCRIPT.index("consent() {"):SCRIPT.index("authorize() {")]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sys/kernel/random"
            path.mkdir(parents=True)
            (path / "uuid").write_text("abc12345-ffff-aaaa-bbbb-cccccccccccc\n")
            code = ('proc="$1"\nmode=yoga\nmodel=TEST\ndrive=fixture\ndisk=fake\nblocks=67108864\n'
                    'lsblk() { :; }\nstop() { exit 1; }\n' + text + '\nconsent\n')
            good = "I\nBACKUPS READY\nERASE fixture abc12345\n"
            for answer in ("", "I\n", "P\n", "y\n", "I\nyes\n", good.replace("fixture", "wrong"),
                           good.replace("abc12345", "abc12346"), good):
                r = sp.run(["sh", "-c", code, "fixture", tmp], input=answer,
                           text=True, capture_output=True, timeout=5)
                self.assertEqual(r.returncode == 0, answer == good)

    def test_identity_and_geometry(self):
        # Only the selection predicate is passed to sh. Simulate device identity.
        text = SCRIPT[SCRIPT.index("select_disk() {"):SCRIPT.index("verify_payload() {")]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            disk = base / "block/nvme0n1"
            (disk / "queue").mkdir(parents=True)
            (base / "class/nvme/nvme0").mkdir(parents=True)
            (base / "class/nvme/nvme0/model").write_text("mock")
            (base / "class/nvme/nvme0/transport").write_text("pcie")
            for key, value in {"size": "67108864", "queue/logical_block_size": "512",
                               "removable": "0", "dev": "1:0", "diskseq": "4"}.items():
                (disk / key).write_text(value + "\n")
            # Pass the simulated sysfs path as an argument. Changing the device
            # under test must never also change the selection rule.
            path = "/sys/devices/1b40000.pcie/pci0005:00/0005:01:00.0/nvme/nvme0/nvme0n1"
            code = ('sys="$1"\nmockpath="$2"\nmode=yoga\nrootbytes=1048576\nfsblock=1024\n'
                    'readlink() { echo "$mockpath"; }\n'
                    'match_node() { :; }\nidle() { :; }\n' + text + '\nselect_disk\n')
            def ok(test=code, device=path):
                return sp.run(["sh", "-c", test, "fixture", tmp, device], capture_output=True,
                              text=True, timeout=5).returncode == 0
            self.assertTrue(ok())
            self.assertFalse(ok(device=path.replace("pci0005:00", "pci0004:00")))
            self.assertFalse(ok(device=path.replace("1b40000.pcie", "1b50000.pcie")))
            self.assertFalse(ok(code.replace("rootbytes=1048576", "rootbytes=34359738368")))
            (disk / "queue/logical_block_size").write_text("4096\n")
            self.assertFalse(ok())
            self.assertTrue(ok(code.replace("fsblock=1024", "fsblock=4096")))
            (disk / "queue/logical_block_size").write_text("512\n")
            (base / "block/nvme1n1").mkdir()
            self.assertFalse(ok())


if __name__ == "__main__":
    unittest.main()
