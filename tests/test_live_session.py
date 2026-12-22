"""Test RAM-only boot isolation with synthetic fixtures and optional pinned media."""
import gzip
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
api = runpy.run_path(str(ROOT / "scripts/build-live.py"))
init = (ROOT / "scripts/live-init").read_text()
iso = api["iso"]
base = api["base"]
img = ROOT / "work/installer-pcie5dt1/SGL-83QR-v1.3.1-Xfce-installer.img"


class LiveSession(unittest.TestCase):
    def test_live_console_and_login(self):
        edit = api["session_file"]
        self.assertIsNone(edit(api["TTY1"], 0o120777, b"/usr/lib/systemd/system/getty@.service"))
        self.assertEqual(edit(api["SHUTDOWN"], 0o120777, b"/usr/lib/systemd/system/reboot.target"),
                         b"/usr/lib/systemd/system/poweroff.target")
        for name in (api["TTY1"], api["SHUTDOWN"]):
            for mode in (0o100644, 0o120777):
                with self.assertRaises(ValueError):
                    edit(name, mode, b"unrecognized")
        self.assertIn("useradd -m -s /usr/bin/bash yoga", init)
        self.assertIn("setsid cttyhack chroot /newroot /usr/bin/passwd yoga", init)
        self.assertIn("getty@tty2.service", " ".join(api["REQUIRED"]))

    @unittest.skipUnless(os.name == "posix", "Requires POSIX shell")
    def test_shell_checks_inert_fixtures(self):
        # Run only the predicates, never the boot script, against ordinary files.
        predicates = init[init.index("no_disks() {"):init.index("mount -t devtmpfs")]
        predicates = predicates.replace("/sys/", "./sys/").replace("/proc/", "./proc/")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def write(path, contents):
                file = root / path
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(contents)
                return file

            def passed(name):
                return subprocess.run(["sh", "-c", predicates + "\n" + name], cwd=root,
                                      capture_output=True, timeout=3).returncode == 0

            self.assertTrue(passed("no_disks"))
            for path in ("block/nvme0n1", "class/nvme/nvme0", "class/pci_bus/0005:00"):
                entry = write("sys/" + path, b"")
                self.assertFalse(passed("no_disks"))
                entry.unlink()
            d = "sys/firmware/devicetree/base/"
            write(d + "compatible", b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0")
            model = write("sys/class/dmi/id/product_name", b"83QR\n")
            for i in range(12):
                write(d + "cpus/cpu@" + str(i), b"")
            for addr in ("pcie@1bf0000", "pcie@1b40000", "pcie@1c00000", "pcie@1b80000",
                         "phy@1bf6000", "phy@1b50000", "phy@1c06000", "phy@1b90000"):
                write(d + "soc@0/" + addr + "/status", b"disabled\0")
            self.assertTrue(passed("board"))
            model.write_bytes(b"wrong\n")
            self.assertFalse(passed("board"))
            model.write_bytes(b"83QR\n")
            write(d + "soc@0/pcie@1b40000/status", b"okay\0")
            self.assertFalse(passed("board"))
            row = b"1 2 0:57 / /newroot rw,relatime - tmpfs tmpfs rw,size=4194304k\n"
            mount = write("proc/self/mountinfo", row)
            self.assertTrue(passed("ram_root"))
            for bad in (row.replace(b"rw,", b"ro,"), row.replace(b"tmpfs tmpfs", b"ext4 /dev/test"),
                        row.replace(b"/newroot", b"/other"), b""):
                mount.write_bytes(bad)
                self.assertFalse(passed("ram_root"))

    def test_archive_profile(self):
        script = str(ROOT / "scripts/restore-installer.py")
        restore = runpy.run_path(script, init_globals={"LIVE": True})
        self.assertEqual(restore["IMAGE"], api["LABEL"] + ".img")
        with self.assertRaises(ValueError):
            runpy.run_path(script, init_globals={"LIVE": True, "SSD_ONLY": True})
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "live-results.json"
            hashes = {api["LABEL"] + ext: "1"*64 for ext in (".img", ".iso")}
            settings = dict(variant="live", tests=restore["TESTS"], sha256=hashes,
                            base_img_sha256=api["RAW"], rootfs_sha256=api["ROOTFS"])
            report.write_text(json.dumps(settings))
            self.assertEqual(restore["report"](Path(tmp)), hashes)
            for key in ("tests", "variant", "base_img_sha256", "rootfs_sha256"):
                report.write_text(json.dumps({**settings, key: "invalid"}))
                with self.assertRaises(ValueError):
                    restore["report"](Path(tmp))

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
