"""Test the private VM archive and process lifecycle without launching QEMU."""
import gzip
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch


HERE = Path(__file__).resolve().parents[1] / "scripts"
vm = runpy.run_path(str(HERE / "test-wifi-vm.py"))
arc = vm["arc"]
READY = (b"SGL-83QR: WIFI-VM-ROOT\r\nSGL-83QR: WIFI-VM-NETWORKMANAGER\r\n"
         b"SGL-83QR: GRAPHICAL-LOGIN\r\n")


def fixture(path, init):
    with gzip.open(path, "wb") as out:
        records = {}
        for name, body in (("init", init), ("live-root/usr/bin/nmcli", b"nmcli"),
                           ("live-root/usr/bin/sgl-wifi", b"tool"), ("live-checksums", b"list"),
                           ("TRAILER!!!", b"")):
            arc["append"](out, records, name, 0o100755 if body else 0, body)


class WifiVM(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "linux", "Linux shell syntax check")
    def test_guest_shell_syntax(self):
        for script in (vm["INIT"], vm["PROBE"]):
            sp.run(["/bin/sh", "-n"], input=script, check=True, timeout=10)

    def test_no_drives_network_input_or_shares(self):
        args = vm["command"]()
        self.assertIn("-no-user-config", args)
        self.assertIn("-nodefaults", args)
        self.assertEqual(args[args.index("-nic") + 1], "none")
        self.assertEqual([args[i+1] for i, arg in enumerate(args) if arg == "-device"],
                         ["virtio-gpu-device"])
        self.assertFalse(set(args) & {"-drive", "-blockdev", "-net", "-netdev", "-fsdev", "-virtfs"})
        for check in (b"NetworkManager.service", b"nmcli -t -f RUNNING general",
                      b"lxdm.service", b"lxdm-greeter", b"/tmp/.X11-unix/X0"):
            self.assertIn(check, vm["PROBE"])
        self.assertNotIn(b"passwd", vm["INIT"] + vm["PROBE"])

    def test_requires_ordered_markers_and_sanitizes_errors(self):
        observed = vm["observed"]
        self.assertTrue(observed(READY))
        self.assertFalse(observed(READY.replace(b"WIFI-VM-NETWORKMANAGER", b"missing")))
        self.assertFalse(observed(b"\n".join(reversed(READY.splitlines()))))
        self.assertFalse(observed(READY.replace(b"GRAPHICAL-LOGIN", b"GRAPHICAL-LOGIN-FAILED")))
        for fault in (b"Kernel panic", b"WIFI-VM-FAIL", b"Oops:"):
            with self.assertRaises(ValueError) as caught:
                observed(READY + fault + b" private serial text")
            self.assertNotIn("private", str(caught.exception))
        for code, reason in ((b"DAEMON", "NetworkManager"), (b"NMCLI", "nmcli"), (b"GREETER", "LXDM")):
            with self.assertRaisesRegex(ValueError, reason):
                observed(b"SGL-83QR: WIFI-VM-FAIL-" + code)

    def test_private_copy_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, kernel = root / "INITRD.GZ", root / "virtual-Image"
            kernel.write_bytes(b"fixture")
            fixture(source, (HERE / "wifi-init").read_bytes())
            before = source.read_bytes()

            def boot(stage):
                self.assertNotEqual(stage, root)
                copy = arc["scan"](stage / "private.cpio.gz")
                original = arc["scan"](source)
                self.assertNotEqual(copy.pop("init"), original.pop("init"))
                copy.pop("live-root/etc/sgl-wifi-vm")
                copy.pop("live-root/etc/systemd/system/sgl-wifi-vm.service")
                self.assertEqual(copy, original)

            context = dict(BUILD=root, VIRTUAL=kernel, VIRTUAL_SHA=vm["digest"](kernel), boot=boot)
            with patch("builtins.print"), patch.dict(vm["smoke"].__globals__, context), \
                    patch("sys.platform", "linux"), \
                    patch("os.geteuid", return_value=1000, create=True):
                self.assertEqual(vm["smoke"](source)["sha256"]["INITRD.GZ"], vm["digest"](source))
                self.assertEqual(source.read_bytes(), before)
                fixture(source, b"unrelated installer")
                with self.assertRaisesRegex(ValueError, "packaged"):
                    vm["smoke"](source)
                kernel.write_bytes(b"different")
                with self.assertRaisesRegex(ValueError, "virtual kernel"):
                    vm["smoke"](source)
                self.assertEqual(set(root.iterdir()), {source, kernel})

    def test_timeout_kills_stalled_guest(self):
        proc = MagicMock()
        proc.poll.return_value = None
        proc.wait.side_effect = sp.TimeoutExpired("qemu", 5)
        with tempfile.TemporaryDirectory() as tmp, patch.object(sp, "Popen") as popen, \
                patch("time.monotonic", side_effect=[0, 999]):
            popen.return_value.__enter__.return_value = proc
            with self.assertRaisesRegex(ValueError, "timed out"):
                vm["boot"](Path(tmp))
            proc.terminate.assert_called_once()
            proc.kill.assert_called_once()


if __name__ == "__main__":
    unittest.main()
