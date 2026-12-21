"""Test RAM-only boot isolation with synthetic fixtures and optional pinned media."""
import gzip
import io
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
api = runpy.run_path(str(ROOT / "scripts/build-live.py"))
init = (ROOT / "scripts/live-init").read_text()
iso = api["iso"]
base = api["base"]
img = ROOT / "work/installer-pcie5dt1/SGL-83QR-v1.3.1-Xfce-installer.img"


class LiveSession(unittest.TestCase):
    def test_no_installation_path(self):
        for token in ("sfdisk", "mkfs", "dd if=", "of=/dev/", "install_system", "nvme0n1",
                      "--setrw", "ERASE", "/dev/root", "autologin", "passwd root"):
            self.assertNotIn(token, init)
        steps = ["board || fail board", "no_disks || fail storage", "mount -t tmpfs",
                 "ram_root && no_disks || fail isolation", "cp -a /live-root/.",
                 "sha256sum -c", "useradd -m", "/usr/bin/passwd yoga",
                 "ram_root && no_disks || fail recheck", "exec switch_root"]
        places = [init.index(step) for step in steps]
        self.assertEqual(places, sorted(places))
        self.assertIn("pcie@1b40000", init)
        self.assertIn("phy@1b50000", init)
        self.assertIn("/sys/block/*", init)

    def test_fstab(self):
        root = b"/dev/root / ext4 defaults,rw 0 1\n"
        other = b"tmpfs /tmp tmpfs defaults 0 0\n"
        self.assertEqual(api["live_fstab"](root + other), other)
        for invalid in (root*2, other, b""):
            with self.assertRaises(ValueError):
                api["live_fstab"](invalid)

    def test_no_payload_or_old_program(self):
        original = b"synthetic ext4"
        record = base["arc"]["append"]
        out, entries = io.BytesIO(), {}
        for name, data in (("init", b"INSTALLER"), ("install-mode", b"yoga\n"),
                           ("fs-block-size", b"4096\n"), ("usr/bin/sh", b"shell"),
                           ("payload/system.ext4", original), ("payload/INITRD.GZ", b"old"),
                           ("TRAILER!!!", b"")):
            record(out, entries, name, 0o100755, data)
        stream = io.BytesIO()
        extract = api["tools_and_root"]
        archive = gzip.compress(out.getvalue())
        with self.assertRaises(ValueError):
            extract(archive, io.BytesIO())
        with patch.dict(extract.__globals__, ROOTFS=api["sha"](original)):
            desktop, kept = extract(archive, stream)
        self.assertEqual(desktop, original)
        self.assertEqual(set(kept), {"usr/bin/sh"})
        self.assertNotIn(b"INSTALLER", stream.getvalue())
        self.assertNotIn(b"payload", stream.getvalue())

    def test_live_metadata(self):
        header = iso["iso9660"](70000, {}, "live")
        self.assertIn(b"SGL_XFCE_LIVE14", header[:128])
        self.assertNotIn(b"INSTALLER", header[:1024])
        self.assertIn(b"No installer", iso["LIVE_INFO"])
        with self.assertRaises(ValueError):
            api["live_tree"](b"untrusted")

    @unittest.skipUnless(img.is_file(), "Requires the archived v1.3.1 raw IMG")
    def test_only_disable_pcie5(self):
        original = base["files"](img.read_bytes())["YOGA.DTB"]
        parsed = api["audit"]["nodes"]
        before = parsed(original)
        after = parsed(api["live_tree"](original))
        self.assertEqual({k for k in before if before[k] != after[k]}, set(api["CHANGES"]))
        for props in after.values():
            if "linux,pci-domain" in props:
                self.assertEqual(props["status"], b"disabled\0")


if __name__ == "__main__":
    unittest.main()
