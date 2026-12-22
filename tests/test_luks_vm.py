"""Synthetic serial and tiny file fixtures. Never launch QEMU or access a disk."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch


luks = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/test-luks-vm.py"))
vm = luks["vm"]
env = luks["rehearse"].__globals__
ENTRY = b"\x1b[1mEnter passphrase for /dev/vda2:\x1b[0m "
VERIFY = b"Verify passphrase: "
FORMAT = ENTRY + b"\r\n" + VERIFY + b"\r\n" + ENTRY + b"\r\n"
DOWN = b"[  45.0] reboot: Power down\r\n"
TRIAL = b"SGL-83QR: LUKS-TRIAL\n" + FORMAT + b"SGL-83QR: LUKS-TRIAL-PASS\n" + DOWN
INSTALL = (b"SGL-83QR: LUKS-FORMAT\r\n" + FORMAT + b"SGL-83QR: LUKS-ROOT-VERIFIED\n"
           b"SGL-83QR: INSTALL-PASS\n" + DOWN)
DISK = (b"SGL-83QR: LUKS-UNLOCK\n" + ENTRY + b"\nSGL-83QR: LUKS-OPEN\n"
        b"SGL-83QR: DISK-ROOT-PASS\nReached target multi-user.target - Multi-User System.\n"
        b"Reached target \033[1mgraphical.target\033[0m - Graphical Interface.\n"
        b"SGL-83QR: NETWORKMANAGER-ACTIVE\nSGL-83QR: GRAPHICAL-LOGIN\r\n")
TRACE = {"trial": TRIAL, "install": INSTALL, "disk": DISK}


class LuksVmTests(unittest.TestCase):
    def test_only_private_disk(self):
        for phase in TRACE:
            cmd = luks["command"](phase, "kernel", "initrd", vm["DEVICES"])
            self.assertIn("-nodefaults", cmd)
            self.assertEqual(cmd[cmd.index("-nic") + 1], "none")
            self.assertEqual(cmd.count("-drive"), 1)
            self.assertIn("file=private.raw", cmd[cmd.index("-drive") + 1].split(","))
            self.assertFalse(set(cmd) & {"-net", "-virtfs", "-fsdev", "-hda", "-bios"})
            words = cmd[cmd.index("-append") + 1].split()
            self.assertEqual("sgl_virt_luks_trial" in words, phase == "trial")
            self.assertIn("sgl_virt_disk" if phase == "disk" else "sgl_virt_install", words)
        self.assertEqual(vm["DISK_BYTES"], 16 * 1024**3)
        self.assertEqual(luks["ROOT_OFFSET"], 2099200 * 512)
        self.assertEqual(luks["LUKS2"], b"LUKS\xba\xbe\x00\x02")

    def replay(self, phase, trace):
        console = luks["Console"](phase)
        replies = sum(console.feed(bytes([byte]), b"synthetic input") for byte in trace)
        return console.waiting, replies

    def test_arbitrarily_split_prompts_and_markers(self):
        self.assertEqual(self.replay("trial", TRIAL.replace(ENTRY, b"Enter passphrase: ")), (None, 3))
        for phase, trace in TRACE.items():
            with self.subTest(phase=phase):
                self.assertEqual(self.replay(phase, trace), (None, 1 if phase == "disk" else 3))
        self.assertEqual(self.replay("install", INSTALL[:-len(DOWN)])[0], "reboot: Power down")
        self.assertEqual(self.replay("disk", DISK.replace(b"GRAPHICAL-LOGIN", b"GRAPHICAL-LOGIN-PENDING"))[0],
                         "GRAPHICAL-LOGIN")

    def test_early_extra_and_out_of_order_events(self):
        for phase, trace in (("trial", ENTRY), ("install", INSTALL.replace(VERIFY, ENTRY)),
                             ("disk", DISK.replace(b"LUKS-OPEN", b"DISK-ROOT-PASS")),
                             ("disk", DISK.replace(b"NETWORKMANAGER-ACTIVE", b"SKIPPED")),
                             ("trial", TRIAL + b"Kernel panic")):
            with self.subTest(phase=phase), self.assertRaises(ValueError):
                self.replay(phase, trace)
        with self.assertRaises(ValueError):
            luks["Console"]("install").feed(INSTALL, b"synthetic input")

    def test_serial_errors_are_sanitized(self):
        with self.assertRaisesRegex(ValueError, "luks-mapping") as failure:
            luks["Console"]("trial").feed(b"SGL-83QR: INSTALL-FAIL luks-mapping\nprivate-console-data",
                                          b"synthetic input")
        self.assertNotIn("private-console-data", str(failure.exception))
        for trace in (b"private-console-data Kernel panic", b"private-console-data synthetic input"):
            with self.assertRaises(ValueError) as raised:
                self.replay("trial", trace)
            self.assertNotIn("private-console-data", str(raised.exception))
            self.assertNotIn("synthetic input", str(raised.exception))

    def simulate(self, fault=None):
        with tempfile.TemporaryDirectory() as scratch:
            stage = Path(scratch)
            kernel = stage / "virtual-Image"
            initrd = stage / "installer.gz"
            installed = stage / "installed.cpio.gz"
            for path in (kernel, initrd, installed):
                path.write_bytes(path.name.encode())
            calls = []

            def fake_boot(directory, phase, image, ram, devices, phrase):
                calls.append(phase)
                self.assertRegex(phrase, rb"^[0-9a-f]{48}$")
                disk = directory / "private.raw"
                self.assertEqual(disk.stat().st_size, 4096)
                if phase == "disk":
                    self.assertEqual((image, ram), (directory / "SGL.EFI", directory / "INITRD.GZ"))
                    return
                self.assertEqual((image, ram), (kernel, initrd))
                if phase == "trial" and fault == "trial":
                    disk.write_bytes(bytes(4095) + b"x")
                if phase == "install" and fault != "header":
                    with disk.open("r+b") as target:
                        target.seek(512)
                        target.write(luks["LUKS2"])

            def mcopy(command, *, cwd, **kwargs):
                self.assertEqual(command[:3], ["mcopy", "-i", "private.raw@@1048576"])
                source = kernel if command[-1] == "SGL.EFI" else installed
                (cwd / command[-1]).write_bytes(b"corrupt" if fault == "esp" else source.read_bytes())

            with patch.dict(env, ROOT_OFFSET=512, boot=fake_boot), \
                    patch.dict(vm, DISK_BYTES=4096, supported_devices=lambda: []), \
                    patch.dict(vm["disk_identity"].__globals__, DISK_BYTES=4096), \
                    patch.object(vm["sp"], "run", mcopy), \
                    patch.object(sys, "platform", "linux"), \
                    patch.object(os, "geteuid", return_value=1000, create=True), \
                    patch.object(luks["secrets"], "token_hex", wraps=luks["secrets"].token_hex) as token:
                if fault:
                    with self.assertRaises(ValueError):
                        luks["rehearse"](stage, kernel, initrd)
                    self.assertEqual(calls, ["trial"] if fault == "trial" else ["trial", "install"])
                else:
                    result = luks["rehearse"](stage, kernel, initrd)
                    self.assertEqual(calls, ["trial", "install", "disk"])
                    self.assertEqual(result["markers"][-2:], ["NETWORKMANAGER-ACTIVE", "GRAPHICAL-LOGIN"])
                    self.assertNotIn(str(stage), json.dumps(result))
                    self.assertNotIn("entry", result["markers"])
                token.assert_called_once_with(24)
            self.assertEqual(set(stage.iterdir()), {kernel, initrd, installed})

    def test_three_phases_and_failure_cleanup(self):
        for issue in (None, "trial", "header", "esp"):
            with self.subTest(issue=issue):
                self.simulate(issue)

    @unittest.skipUnless(os.name == "posix", "Requires POSIX pipes")
    def test_pipe_only_conversation(self):
        # A tiny Python process stands in for the serial port. It discards every
        # input line in memory and emits only fixed fragments of the fake trace.
        script = """
import sys
for fragment in (b'SGL-83QR: LUKS-TRIAL\\nEnter passphrase for /file: ',
                 b'\\nVerify passphrase: ', b'\\nEnter passphrase for /file: '):
    sys.stdout.buffer.write(fragment)
    sys.stdout.flush()
    assert len(sys.stdin.buffer.readline()) == 49
print('\\nSGL-83QR: LUKS-TRIAL-PASS\\nreboot: Power down')
"""
        phrase = luks["secrets"].token_hex(24).encode()
        with tempfile.TemporaryDirectory() as scratch, \
                patch.dict(env, command=lambda *args: [sys.executable, "-c", script]), \
                redirect_stdout(io.StringIO()) as output:
            luks["boot"](Path(scratch), "trial", "kernel", "ram", [], phrase)
            self.assertNotIn(phrase.decode(), output.getvalue())
            self.assertNotIn("Enter passphrase", output.getvalue())
            self.assertEqual(list(Path(scratch).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
