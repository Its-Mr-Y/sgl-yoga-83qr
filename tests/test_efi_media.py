"""Mock QEMU serial output only. These tests never start a VM."""
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import MagicMock, patch


efi = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/test-efi-media.py"))
SERIAL = (b"\033[2JSGL12-A  BLUE\r\nSGL12-B AMBER\r\nSGL12-C GREEN\r\n"
          b"EFI stub: Loaded initrd from command line option\r\n"
          b"EFI stub: Using DTB from command line\r\n"
          b"EFI stub: Exiting boot services...\r\n")


class MediaBootTests(unittest.TestCase):
    def test_media_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            iso = Path(tmp) / "input.iso"
            img = Path(tmp) / "input.img"
            iso.touch()
            img.touch()
            self.assertEqual(efi["inputs"](iso, img),
                             [(iso, ("optical", "usb")), (img, ("usb",))])
            self.assertEqual(efi["inputs"](iso, None), [(iso, ("optical", "usb"))])
            with self.assertRaises(ValueError):
                efi["inputs"](img, iso)
            directory = Path(tmp) / "directory.iso"
            directory.mkdir()
            with self.assertRaises(ValueError):
                efi["inputs"](directory, None)

    def test_read_only(self):
        for kind, model in (("optical", "scsi-cd"), ("usb", "usb-storage")):
            cmd = efi["command"]("QEMU_EFI.fd", kind)
            self.assertEqual(cmd[cmd.index("-cpu") + 1], "neoverse-v1")
            self.assertEqual(cmd[cmd.index("-nic") + 1], "none")
            self.assertEqual(cmd[cmd.index("-display") + 1], "none")
            self.assertIn("-nodefaults", cmd)
            self.assertEqual(cmd.count("-drive"), 1)
            drive = cmd[cmd.index("-drive") + 1].split(",")
            self.assertIn("readonly=on", drive)
            self.assertIn("format=raw", drive)
            self.assertIn("file=medium.raw", drive)
            self.assertEqual("media=cdrom" in drive, kind == "optical")
            self.assertTrue(any(arg.startswith(model + ",") for arg in cmd))

    def test_order_and_errors(self):
        seen = efi["observed"]
        self.assertEqual(seen(SERIAL), 6)
        self.assertEqual(seen(SERIAL.replace(b"12-C", b"11-C")), 2)
        self.assertEqual(seen(SERIAL.replace(b"SGL12-B", b"SGL12-C")), 1)
        self.assertEqual(seen(SERIAL.replace(b"initrd", b"\033[0minitrd")), 6)
        for extra in (b"SGL12-ERR", b"Exit boot services failed", b"Kernel panic"):
            with self.assertRaises(ValueError):
                seen(SERIAL + extra)

    def test_stop_on_handoff(self):
        process = MagicMock()
        process.__enter__.return_value = process
        process.poll.return_value = None

        def fake_launch(cmd, *, cwd, stdin, stdout):
            stdout.write(SERIAL)
            stdout.flush()
            return process

        with tempfile.TemporaryDirectory() as tmp, patch.object(efi["sp"], "Popen", fake_launch):
            efi["probe"](Path(tmp), "QEMU_EFI.fd", "optical")
            process.terminate.assert_called_once()
            process.wait.assert_called_once_with(timeout=5)
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_deadline(self):
        process = MagicMock()
        process.__enter__.return_value = process
        process.poll.return_value = None
        with tempfile.TemporaryDirectory() as tmp, patch.object(efi["sp"], "Popen", return_value=process), \
                patch.object(efi["time"], "monotonic", side_effect=[0, 80]):
            with self.assertRaisesRegex(ValueError, "0/6 markers"):
                efi["probe"](Path(tmp), "QEMU_EFI.fd", "usb")
            process.terminate.assert_called_once()


if __name__ == "__main__":
    unittest.main()
