"""Installed-root contract and fake sysfs. Never invoke PID 1 or cryptsetup."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


INIT = Path(__file__).resolve().parents[1] / "scripts/luks-disk-init"
SCRIPT = INIT.read_text("ascii")
HELPERS = SCRIPT[SCRIPT.index("detect_board()"):SCRIPT.index("unlock()")]
UNLOCK = SCRIPT[SCRIPT.index("unlock()"):SCRIPT.index("# Console stays open")]
MAIN = SCRIPT[SCRIPT.index("# Console stays open"):]


class UnlockContract(unittest.TestCase):
    def test_interactive_only(self):
        self.assertIn('[ "$$" -eq 1 ] || exit 1', SCRIPT)
        self.assertNotRegex(SCRIPT, r"\b(?:mkfs|dd|sfdisk|luksFormat|autologin|eval|reboot)\b|"
                                    r"--(?:key-file|volume-key-file|batch-mode)|exec /bin/sh")
        self.assertNotRegex(HELPERS, r"\b(?:mount|umount|cryptsetup|switch_root|poweroff|exec)\b")
        self.assertIn('terminal="$dev/ttyAMA0"', HELPERS)
        self.assertIn('terminal="$dev/tty1"', HELPERS)
        self.assertIn('levels=$(cat "$proc/sys/kernel/printk")', UNLOCK)
        self.assertNotIn('read -r level', UNLOCK)
        self.assertNotRegex(UNLOCK, r"read .*terminal|read .*tty|set -x")
        at = -1
        for step in ('stty -g', 'stty -echo -echonl', 'SGL-83QR: LUKS-UNLOCK',
                     'setsid cttyhack cryptsetup open --type luks2 --tries 3 "$dev/$part" sglroot',
                     '< "$terminal" > "$terminal" 2>&1', 'opened=yes', 'stty "$settings"'):
            at = UNLOCK.index(step, at + 1)
        self.assertIn("cryptsetup close sglroot", SCRIPT)
        self.assertIn("SGL-83QR: DISK-FAIL", SCRIPT)

    @unittest.skipUnless(os.name == "posix", "Requires POSIX sh")
    def test_console_level_without_newline(self):
        snippet = UNLOCK[UNLOCK.index("levels=$("):UNLOCK.index("settings=$(")]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sys/kernel/printk"
            path.parent.mkdir(parents=True)
            for raw, number in (("7\t4\t1\t7\n", "7"), ("10\t4\t1\t7", "10"), ("4", "4")):
                path.write_text(raw)
                result = subprocess.run(["sh", "-c", 'proc=$1\n' + snippet + 'echo "$level"',
                                         "test", tmp], capture_output=True, check=True, text=True)
                self.assertEqual(result.stdout, number + "\n")

    def test_only_the_mapper_can_be_mounted(self):
        self.assertEqual(re.findall(r'^(?:\s*)device=(.*)$', SCRIPT, re.M), ['"$dev/$dm"'])
        self.assertEqual(re.findall(r"mount -t ext4 (.*) \|\|", MAIN),
                         ['-o ro,noload "$device" "$root"', '-o rw "$device" "$root"'])
        for fragment in ('"$mapped/dm/name")" = sglroot', '"$mapped"/slaves/*',
                         '"$node/$part"/holders/*', 'match_node "$dm" "$mapped"',
                         '[ -b "$dev/$1" ]', 'stat -c', 'SGL83QR-v18-luks', 'ID=sgl'):
            self.assertIn(fragment, HELPERS)
        at = -1
        for step in ("detect_board || fail", "/run/cryptsetup", "/dev/mapper/control",
                     "wait_for_partition || fail", 'cryptsetup isLuks --type luks2 "$dev/$part"',
                     "unlock || fail", "wait_for_mapping || fail", "SGL-83QR: LUKS-OPEN",
                     "mount -t ext4 -o ro,noload", "mount_matches ro && installed_root",
                     'umount "$root"', 'mapping && [ "$map_id" = "$unlocked" ]',
                     "root_link || fail", "mount -t ext4 -o rw",
                     'mapping && [ "$map_id" = "$unlocked" ]', "mount_matches rw && installed_root",
                     "umount /sys && umount /proc", "mount -o move /dev /newroot/dev",
                     "SGL-83QR: DISK-ROOT-PASS", "exec switch_root /newroot /sbin/init"):
            at = MAIN.index(step, at + 1)


@unittest.skipUnless(os.name == "posix", "Requires POSIX sh and symlinks")
class FakeDisk(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.dt = self.base / "sys/firmware/devicetree/base"
        self.dt.mkdir(parents=True)
        self.cmdline = self.base / "cmdline"
        self.cmdline.write_text("console=ttyAMA0 sgl_virt_disk panic=-1\n")
        (self.dt / "compatible").write_bytes(b"linux,dummy-virt\0")
        self.disks = self.base / "sys/block"
        self.disks.mkdir()
        self.dev = self.base / "dev"
        self.dev.mkdir()

    def check(self, snippet, status=0):
        # Replace only the devtmpfs block-special-file check with ordinary files.
        setup = r'''
sys="$1/sys"; proc="$1"; dev="$1/dev"; root="$1/newroot"
match_node() { [ "$(cat "$2/dev")" = "$(cat "$dev/$1")" ]; }
'''
        result = subprocess.run(["sh", "-c", HELPERS + setup + snippet, "test", str(self.base)],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        return result.stdout.strip()

    @staticmethod
    def put(folder, files):
        for name, value in files.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{value}\n")

    def disk(self, yoga=False):
        route, drive, count = ("1b40000.pcie/pci0005:00/0005:00:00.0/nvme/nvme0",
                               "nvme0n1", 2000409264) if yoga else ("virtio0/block", "vda", 33554432)
        node = self.base / route / drive
        self.put(node, {"ro": 0, "removable": 0, "dev": "253:0", "diskseq": 123, "size": count,
                        "queue/logical_block_size": 512})
        (self.disks / drive).symlink_to(node)
        self.put(self.dev, {drive: "253:0"})
        for n, label, start, size in ((1, "ESP", 2048, 2097152),
                                      (2, "ROOT", 2099200, count - 2099200 - 33)):
            name = drive + ("p" if yoga else "") + str(n)
            self.put(node / name, {"partition": n, "ro": 0, "start": start, "size": size,
                                   "uevent": "PARTNAME=SGL83QR-" + label, "dev": f"253:{n}"})
            self.put(self.dev, {name: f"253:{n}"})
        self.part = node / name
        (self.part / "holders").mkdir()

    def mapper(self):
        self.mapped = self.disks / "dm-7"
        self.put(self.mapped, {"dm/name": "sglroot", "dm/suspended": 0, "ro": 0,
                               "dev": "254:7", "diskseq": 789})
        self.put(self.dev, {"dm-7": "254:7"})
        (self.mapped / "slaves").mkdir()
        (self.mapped / "slaves" / self.part.name).symlink_to(self.part)
        (self.part / "holders/dm-7").symlink_to(self.mapped)

    def test_vm_guard_and_partition(self):
        subprocess.run(["sh", "-n", str(INIT)], check=True)
        self.disk()
        self.assertEqual(self.check('detect_board && wait_for_partition && echo "$mode $part"'),
                         "vm vda2")
        for item in ("", "sgl_virt_install", "sgl_virt_disk=1"):
            self.cmdline.write_text(item)
            self.check("detect_board", 1)
        self.cmdline.write_text("sgl_virt_disk")
        self.put(self.part, {"start": 2099201})
        self.check("detect_board && select_partition", 1)
        self.put(self.part, {"start": 2099200, "uevent": "PARTNAME=OTHER"})
        self.check("detect_board && select_partition", 1)

    def test_usb_drives_do_not_block_boot(self):
        self.disk()
        stick = self.base / "xhci-hcd.1.auto/usb1/1-1/1-1:1.0/host0/target0:0:0/0:0:0:0/block/sda"
        self.put(stick, {"dev": "8:0", "removable": 1})
        (self.disks / "sda").symlink_to(stick)
        go = "detect_board && wait_for_partition && original=$identity && "
        self.assertEqual(self.check(go + 'echo "$part"'), "vda2")
        self.mapper()
        self.check("detect_board && select_partition && original=$identity && mapping")
        # A second internal drive is still refused.
        other = self.base / "virtio1/block/vdb"
        self.put(other, {"dev": "253:16"})
        (self.disks / "vdb").symlink_to(other)
        self.check("sleep() { return 1; }; detect_board && wait_for_partition", 1)
        self.check("detect_board && select_partition && original=$identity && mapping", 1)

    def test_yoga_topology(self):
        self.cmdline.write_text("console=tty0")
        (self.dt / "compatible").write_bytes(b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0")
        for n in range(12):
            (self.dt / f"cpus/cpu@{n}").mkdir(parents=True)
        self.put(self.base / "sys/class", {"dmi/id/product_name": "83QR", "nvme/nvme0/transport": "pcie",
                                         "nvme/nvme0/model": "fixture"})
        soc = self.dt / "soc@0"
        for domain, (bus, phy) in enumerate((("1bf0000", "1bf6000"), ("1b40000", "1b50000"),
                                              ("1c00000", "1c06000"), ("1b80000", "1b90000")), 4):
            for item in ("pcie@" + bus, "phy@" + phy):
                (soc / item).mkdir(parents=True)
                (soc / item / "status").write_bytes(b"okay\0" if domain < 6 else b"disabled\0")
            (soc / ("pcie@" + bus) / "linux,pci-domain").write_bytes(domain.to_bytes(4, "big"))
        self.disk(yoga=True)
        self.assertEqual(self.check('detect_board && wait_for_partition && echo "$mode $part"'),
                         "yoga nvme0n1p2")
        self.cmdline.write_text("sgl_virt_disk")
        self.check("detect_board", 1)
        self.cmdline.write_text("console=tty0")
        (soc / "pcie@1bf0000/status").write_bytes(b"disabled\0")
        self.check("detect_board", 1)

    def test_mapper_binding_and_identity(self):
        self.disk()
        self.mapper()
        prefix = "detect_board && select_partition && original=$identity && "
        self.check("detect_board && wait_for_partition", 1)
        self.assertEqual(self.check(prefix + 'mapping && root_link && readlink "$dev/root"'),
                         str(self.dev / "dm-7"))
        self.check(prefix + 'original=changed; mapping', 1)
        self.put(self.mapped, {"dm/name": "other"})
        self.check(prefix + "mapping", 1)
        self.put(self.mapped, {"dm/name": "sglroot", "dm/suspended": 1})
        self.check(prefix + "mapping", 1)
        self.put(self.mapped, {"dm/suspended": 0})
        slave = self.mapped / "slaves/vda2"
        slave.unlink()
        slave.symlink_to(self.part.parent / "vda1")
        self.check(prefix + "mapping", 1)

    def test_installed_system_and_mount(self):
        root = self.base / "newroot"
        self.put(root, {"etc/sgl-83qr-installed": "SGL83QR-v18-luks", "usr/lib/os-release": "ID=sgl",
                        "usr/lib/systemd/systemd": "fixture"})
        (root / "usr/lib/systemd/systemd").chmod(0o755)
        (root / "dev").mkdir()
        (root / "usr/sbin").mkdir()
        (root / "sbin").symlink_to("usr/sbin")
        (root / "usr/sbin/init").symlink_to("../lib/systemd/systemd")
        self.check("installed_root")
        for marker in ("SGL83QR-v1", "SGL83QR-v18-luks\nextra"):
            self.put(root, {"etc/sgl-83qr-installed": marker})
            self.check("installed_root", 1)
        self.put(root, {"etc/sgl-83qr-installed": "SGL83QR-v18-luks", "usr/lib/os-release": "ID=other"})
        self.check("installed_root", 1)
        self.put(self.base, {"self/mountinfo": f"5 1 254:7 / {root} ro,relatime - ext4 /dev/dm-7 ro"})
        self.check("devno=254:7; mount_matches ro")
        self.check("devno=253:2; mount_matches ro", 1)
        self.check("devno=254:7; mount_matches rw", 1)


if __name__ == "__main__":
    unittest.main()
