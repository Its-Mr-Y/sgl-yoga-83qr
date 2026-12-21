"""Installer VM unit tests. No real emulator, disk, partition or firmware access."""
import hashlib
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import MagicMock, patch


vm = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/test-install-vm.py"))
env = vm["rehearse"].__globals__
INSTALL = b"SGL-83QR: INSTALL-PASS\r\n[  45.812] reboot: Power down\r\n"
TARGETS = (b"SGL-83QR: DISK-ROOT-PASS\r\n[  OK  ] Reached target multi-user.target - Multi-User System.\n"
           b"[  OK  ] Reached target \033[1mgraphical.target\033[0m - Graphical Interface.\n")
LOGIN = b"SGL-83QR: GRAPHICAL-LOGIN\r\n"
DISK = TARGETS + LOGIN


class InstallTests(unittest.TestCase):
    def test_only_scratch(self):
        self.assertEqual(vm["DISK_BYTES"], 16 * 1024**3)
        for mode in ("install", "disk"):
            cmd = vm["command"](mode, "kernel", "rd", vm["DEVICES"])
            self.assertEqual(cmd.count("-drive"), 1)
            self.assertIn("file=private.raw", cmd[cmd.index("-drive")+1].split(","))
            self.assertIn("virtio-blk-device,drive=vm", cmd)
            self.assertEqual(cmd[cmd.index("-global")+1], "virtio-mmio.force-legacy=off")
            self.assertTrue(all(device in cmd for device in vm["DEVICES"]))
            for flag, value in (("-m", "4096"), ("-cpu", "max"), ("-nic", "none"),
                                ("-monitor", "none"), ("-display", "none")):
                self.assertEqual(cmd[cmd.index(flag) + 1], value)
            self.assertIn("sgl_virt_" + mode, cmd[-1].split())
            self.assertEqual("systemd.unit=graphical.target" in cmd[-1], mode == "disk")
            self.assertFalse(set(cmd) & {"-net", "-bios", "-virtfs", "-fsdev", "-hda"})
        with self.assertRaises(ValueError):
            vm["command"]("install", "kernel", "rd", ["virtio-net-device"])

    def test_markers(self):
        seen = vm["observed"]
        self.assertTrue(seen("install", INSTALL))
        self.assertFalse(seen("install", INSTALL.splitlines()[0]))
        self.assertTrue(seen("disk", DISK))
        self.assertFalse(seen("disk", b"\n".join(DISK.splitlines()[:-1])))
        self.assertFalse(seen("disk", b"\n".join(reversed(DISK.splitlines()))))
        self.assertFalse(seen("disk", DISK.replace(b"DISK-ROOT-PASS", b"RAM-ROOT-RO")))
        self.assertTrue(seen("disk", b"SGL-83QR: DISK-ROOT-PASS\nReached target Multi-User System."
                                     b"\nReached target Graphical Interface.\n" + LOGIN))
        for error in (b"INSTALL-FAIL", b"DISK-ROOT-FAIL", b"reboot: Restarting system",
                      b"Kernel panic", b"Failed to start lxdm.service"):
            with self.assertRaises(ValueError):
                seen("disk", DISK + error)

    def test_login_required_after_graphical_target(self):
        seen = vm["observed"]
        self.assertFalse(seen("disk", TARGETS))
        self.assertFalse(seen("disk", LOGIN + TARGETS))
        self.assertFalse(seen("disk", TARGETS + b"SGL-83QR: GRAPHICAL-LOGIN-PENDING\n"))
        self.assertFalse(seen("disk", b"\n".join(TARGETS.splitlines()[:-1]) + b"\n" + LOGIN))
        for output in (TARGETS, DISK):
            with self.assertRaisesRegex(ValueError, "GRAPHICAL-FAIL"):
                seen("disk", output + b"SGL-83QR: GRAPHICAL-FAIL\n")

    def test_install_requires_exit_zero(self):
        process = MagicMock()
        process.__enter__.return_value = process
        process.poll.return_value = process.returncode = 1

        def fake_launch(cmd, *, stdout, **kwargs):
            stdout.write(INSTALL)
            return process

        with tempfile.TemporaryDirectory() as temp, patch.object(vm["sp"], "Popen", fake_launch):
            with self.assertRaisesRegex(ValueError, "exit cleanly"):
                vm["boot"](Path(temp), "install", "kernel", "rd", [])

    def simulate(self, scratch, corrupt=False):
        stage = Path(scratch)
        kernel = stage / "Image"
        initrd = stage / "installer.gz"
        installed = stage / "installed.cpio.gz"
        kernel.write_bytes(b"virtual kernel")
        initrd.write_bytes(b"virtual installer")
        installed.write_bytes(b"installed initrd")
        calls = []

        def fake_boot(directory, mode, image, rd, devices):
            disk = directory / vm["DISK"]
            calls.append(mode)
            if mode == "install":
                self.assertEqual((image, rd), (kernel, initrd))
                self.assertEqual(disk.read_bytes(), bytes(1024))
                with disk.open("r+b") as stream:
                    stream.write(b"only the scratch file")
            else:
                self.assertEqual((image, rd), (directory / "SGL.EFI", directory / "INITRD.GZ"))
                self.assertTrue(disk.read_bytes().startswith(b"only the scratch file"))

        def fake_mcopy(cmd, *, cwd, **kwargs):
            self.assertEqual(cmd[:3], ["mcopy", "-i", "private.raw@@1048576"])
            self.assertEqual(cmd[3], "::/" + cmd[4])
            actual = kernel if cmd[4] == "SGL.EFI" else installed
            (cwd / cmd[4]).write_bytes(actual.read_bytes() + (b"changed" if corrupt else b""))

        # Keep the simulated scratch file tiny, including on non-sparse filesystems.
        with patch.dict(env, DISK_BYTES=1024, boot=fake_boot, supported_devices=lambda: []), \
                patch.object(vm["sp"], "run", fake_mcopy), \
                patch.object(vm["sys"], "platform", "linux"), \
                patch.object(vm["os"], "geteuid", return_value=1000, create=True):
            if corrupt:
                with self.assertRaisesRegex(ValueError, "readback mismatch"):
                    vm["rehearse"](stage, kernel, initrd)
                self.assertEqual(calls, ["install"])
            else:
                result = vm["rehearse"](stage, kernel, initrd)
                self.assertEqual(calls, ["install", "disk"])
                self.assertEqual(result["markers"][-2:], ["graphical.target", "GRAPHICAL-LOGIN"])
                self.assertEqual(result["sha256"]["INITRD.GZ"],
                                 hashlib.sha256(installed.read_bytes()).hexdigest())
                self.assertNotIn(str(stage), json.dumps(result))
        self.assertEqual(set(stage.iterdir()), {kernel, installed, initrd})

    def test_cold_boot_and_cleanup(self):
        with tempfile.TemporaryDirectory() as scratch:
            self.simulate(scratch)

    def test_mismatch_prevents_boot_and_cleans(self):
        with tempfile.TemporaryDirectory() as scratch:
            self.simulate(scratch, corrupt=True)


if __name__ == "__main__":
    unittest.main()
