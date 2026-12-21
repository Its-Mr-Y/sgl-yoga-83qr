"""Installed initrd checks. Never run the PID 1 entry point or mount a disk."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


INIT = Path(__file__).resolve().parents[1] / "scripts/disk-init"
SCRIPT = INIT.read_text(encoding="ascii")
HELPERS = SCRIPT[SCRIPT.index("detect_board()"):SCRIPT.index("# Console stays open")]
MAIN = SCRIPT[SCRIPT.index("# Console stays open"):]


class BootContract(unittest.TestCase):
    def test_order_and_gate(self):
        self.assertIn('[ "$$" -eq 1 ] || exit 1', SCRIPT)
        self.assertIn("SGL-83QR: DISK-FAIL", SCRIPT)
        self.assertIn("poweroff -f", SCRIPT)
        self.assertNotRegex(SCRIPT, r"\b(?:dd|mkfs|fdisk|parted|swapon|efibootmgr)\b|exec /bin/sh")
        self.assertNotRegex(SCRIPT, r"\bnvme\d+n\d+")
        self.assertNotIn("remount", MAIN)
        self.assertIn("PARTNAME=SGL83QR-ROOT", HELPERS)
        self.assertIn('ln -s "$device" "$dev/root"', HELPERS)
        self.assertIn('[ -b "$device" ] && [ ! -L "$device" ]', HELPERS)
        self.assertEqual(re.findall(r"mount -t ext4 -o (\S+)", MAIN), ["ro,noload", "rw"])
        pos = -1
        for item in ("detect_board || fail", "wait_for_root || fail", "mount -t ext4 -o ro,noload",
                     "mount_matches ro && installed_root", 'umount "$root"', "select_root &&",
                     "device_matches || fail changed", "root_link || fail", "command -v switch_root",
                     "mount -t ext4 -o rw", "mount_matches rw && installed_root",
                     "umount /sys && umount /proc", "mount -o move /dev /newroot/dev",
                     "SGL-83QR: DISK-ROOT-PASS", "exec switch_root /newroot /sbin/init"):
            pos = MAIN.index(item, pos + 1)
        self.assertEqual(SCRIPT.count("SGL-83QR: DISK-ROOT-PASS"), 1)

    def test_helpers_have_no_system_actions(self):
        self.assertNotRegex(HELPERS, r"\b(?:mount|umount|switch_root|poweroff|reboot|exec)\b")
        for gate in ["linux,dummy-virt", '" sgl_virt_disk "', "qcom,mahua", "83QR",
                     "SGL83QR-v1", "ID=sgl", '"$root/sbin/init"', '"$seconds" -lt 30']:
            self.assertIn(gate, HELPERS)


@unittest.skipUnless(os.name == "posix", "POSIX sh and symlinks required")
class DiskFixtures(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name)
        self.dev = self.base / "dev"
        self.dev.mkdir()
        self.dt = self.base / "firmware/devicetree/base"
        (self.dt / "cpus").mkdir(parents=True)
        self.compat = self.dt / "compatible"
        self.cmd = self.base / "cmdline"
        self.compat.write_bytes(b"linux,dummy-virt\0")
        self.cmd.write_text("console=ttyAMA0 sgl_virt_disk panic=0\n")
        self.root = self.base / "installed"

    def check(self, snippet, status=0):
        setup = 'sys="$1"; proc="$1"; dev="$1/dev"; root="$1/installed"\n'
        result = subprocess.run(["sh", "-c", setup + HELPERS + snippet, "test", str(self.base)],
                                text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, status, result.stderr or result.stdout)
        return result.stdout.strip()

    def drive(self, name, index=2, label="SGL83QR-ROOT"):
        disk = self.base / "block" / name
        disk.mkdir(parents=True, exist_ok=True)
        (disk / "removable").write_text("0\n")
        (disk / "ro").write_text("0\n")
        part = disk / (name + ("p" if name.startswith("nvme") else "") + str(index))
        part.mkdir()
        (part / "uevent").write_text(f"DEVTYPE=partition\nPARTNAME={label}\n")
        (part / "partition").write_text(f"{index}\n")
        (part / "dev").write_text(f"259:{index}\n")
        (part / "ro").write_text("0\n")
        link = self.base / "class/block" / part.name
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(part, target_is_directory=True)
        return part

    def test_vm_requires_both_signals(self):
        subprocess.run(["sh", "-n", str(INIT)], check=True)
        self.assertEqual(self.check('detect_board && echo "$mode"'), "vm")
        for cmd in ("", "sgl_virt_disk=1", "xsgl_virt_disk", "sgl_virt_disk-test", "sgl_virt_live"):
            self.cmd.write_text(cmd)
            self.check("detect_board", 1)
        self.cmd.write_text("sgl_virt_disk")
        self.compat.write_bytes(b"linux,dummy-virt\0qcom,mahua\0")
        self.check("detect_board", 1)

    def test_yoga_and_nvme(self):
        self.compat.write_bytes(b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0")
        for i in range(12):
            (self.dt / "cpus" / f"cpu@{i}").mkdir()
        self.check("detect_board", 1)
        self.cmd.write_text("console=tty0")
        product = self.base / "class/dmi/id/product_name"
        product.parent.mkdir(parents=True)
        product.write_text("wrong\n")
        self.check("detect_board", 1)
        product.write_text("83QR\n")
        self.drive("nvme7n3", 11)
        self.assertEqual(self.check('detect_board && select_root && echo "$mode $part"'),
                         "yoga nvme7n3p11")
        (self.dt / "cpus/cpu@12").mkdir()
        self.check("detect_board", 1)
        self.drive("nvme8n1", label="ESP")
        self.check("mode=yoga; select_root", 2)

    def test_virtual_disk_and_ambiguity(self):
        self.check("mode=vm; select_root", 1)
        p = self.drive("vda", 7)
        self.assertEqual(self.check('mode=vm; select_root && echo "$part:$devno"'), "vda7:259:7")
        for flag in (p / "ro", p.parent / "removable", p.parent / "ro"):
            flag.write_text("1\n")
            self.check("mode=vm; select_root", 2)
            flag.write_text("0\n")
        (p / "partition").write_text("3\n")
        self.check("mode=vm; select_root", 2)
        (p / "partition").write_text("7\n")
        self.drive("vda", 8)
        self.check("mode=vm; select_root", 2)

    def test_foreign_partition_and_deadline(self):
        self.drive("vda", label="SGL83QR-ROOT-other")
        self.assertEqual(self.check('sleep() { :; }; mode=vm; wait_for_root || echo "$seconds"'), "30")
        self.drive("sda")
        self.check("mode=vm; select_root", 2)
        self.check("mode=yoga; select_root", 1)

    def test_installed_root(self):
        for folder in ("etc", "usr/lib/systemd", "usr/sbin", "dev"):
            (self.root / folder).mkdir(parents=True)
        (self.root / "sbin").symlink_to("usr/sbin")
        init = self.root / "usr/sbin/init"
        init.symlink_to("../lib/systemd/systemd")
        systemd = self.root / "usr/lib/systemd/systemd"
        systemd.write_bytes(b"inert")
        systemd.chmod(0o755)
        release = self.root / "usr/lib/os-release"
        release.write_text("ID=sgl\n")
        stamp = self.root / "etc/sgl-83qr-installed"
        stamp.write_text("SGL83QR-v1\n")
        self.check("installed_root")
        for file, wrong in ((release, "ID=other"), (stamp, "SGL83QR-v11")):
            good = file.read_text()
            file.write_text(wrong)
            self.check("installed_root", 1)
            file.write_text(good)
        init.unlink()
        init.symlink_to("/usr/lib/systemd/systemd")
        self.check("installed_root", 1)

    def test_device_link_exclusive(self):
        cmd = 'device="$dev/vda9"; root_link'
        root_link = self.dev / "root"
        self.check(cmd)
        self.check(cmd)
        self.assertEqual(os.readlink(root_link), str(self.dev / "vda9"))
        self.check('device="$dev/vda4"; root_link', 1)
        self.assertEqual(os.readlink(root_link), str(self.dev / "vda9"))
        root_link.unlink()
        root_link.write_text("leave intact")
        self.check(cmd, 1)
        self.assertEqual(root_link.read_text(), "leave intact")

    def test_mount_type_identity_and_mode(self):
        log = self.base / "self/mountinfo"
        log.parent.mkdir()
        for num, actual, fs, expected, status in (
                ("259:7", "ro", "ext4", "ro", 0), ("259:7", "rw", "ext4", "rw", 0),
                ("259:7", "rw", "ext4", "ro", 1), ("259:7", "ro", "tmpfs", "ro", 1),
                ("8:2", "ro", "ext4", "ro", 1)):
            log.write_text(f"13 1 {num} / {self.root} {actual},relatime - {fs} /dev/vda7 {actual}\n")
            self.check(f"devno=259:7; mount_matches {expected}", status)


if __name__ == "__main__":
    unittest.main()
