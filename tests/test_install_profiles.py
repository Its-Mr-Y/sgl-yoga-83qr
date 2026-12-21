"""Offline checks for the two Yocto installer payloads. No real devices or mounts."""
import os
from pathlib import Path
import re
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
IMAGES = ROOT / "meta-sgl-lenovo-glymur/recipes-core/images"
DISK = (IMAGES / "sgl-yoga-disk.bb").read_text()
INSTALLER = (IMAGES / "sgl-yoga-installer.bb").read_text()
DESKTOP = (IMAGES / "sgl-yoga-desktop.bb").read_text()


def run_hook(recipe, root, features=""):
    # Exercise the recipe's Python hook in a synthetic directory. The fixture
    # uses only regular files and relative links, including the getty link.
    name, body = re.search(r"python (sgl_\w+)\(\) \{\n(.+?)\n\}", recipe, re.S).groups()
    props = dict(IMAGE_ROOTFS=str(root), IMAGE_FEATURES=features, DISTRO="sgl",
                 MACHINE="yoga-83qr", TARGET_ARCH="aarch64", INIT_MANAGER="systemd",
                 MACHINE_FEATURES="keyboard usbhost", DISTRO_FEATURES="x11 systemd pam")
    props["PREFERRED_PROVIDER_virtual/kernel"] = "linux-dummy"

    def fatal(message):
        raise ValueError(message)

    def resolve(path, base):
        result = Path(path).resolve(strict=True)
        result.relative_to(Path(base).resolve())
        return str(result)

    oe = ModuleType("oe")
    oe.path = ModuleType("oe.path")
    oe.path.realpath = resolve
    env = dict(d=SimpleNamespace(getVar=props.get), bb=SimpleNamespace(fatal=fatal))
    with patch.dict(sys.modules, {"oe": oe, "oe.path": oe.path}):
        exec(compile("def " + name + "():\n" + body, name, "exec"), env)
        env[name]()


def fixture(root, path, value="fixture\n"):
    result = root / path
    result.parent.mkdir(parents=True, exist_ok=True)
    result.write_text(value)
    result.chmod(0o755)
    return result


class InstallProfiles(unittest.TestCase):
    def test_both_targets(self):
        config = (ROOT / "kas/yoga-83qr-install.yml").read_text()
        self.assertIn("    - kas/yoga-83qr-system.yml", config)
        self.assertIn("target:\n  - sgl-yoga-disk\n  - sgl-yoga-installer\n", config)
        self.assertIn('SERIAL_CONSOLES = ""', config)
        self.assertIn('IMAGE_FSTYPES = "ext4"', DISK)
        self.assertIn('IMAGE_NAME_SUFFIX = ""', DISK)
        self.assertIn('IMAGE_FEATURES = ""', DISK)
        self.assertIn('SYSTEMD_DEFAULT_TARGET:pn-sgl-yoga-disk = "multi-user.target"', DISK)
        self.assertIn("require recipes-core/images/sgl-yoga-rescue.bb", INSTALLER)
        for name in ("shadow", "shadow-base", "util-linux-agetty", "e2fsprogs-e2fsck"):
            self.assertIn(name, DISK.replace('"', " ").split())
        for name in ("coreutils", "dosfstools", "e2fsprogs-e2fsck", "e2fsprogs-resize2fs",
                     "util-linux-sfdisk", "util-linux-blkid", "util-linux-blockdev",
                     "util-linux-lsblk", "util-linux-mount", "util-linux-umount"):
            self.assertIn(name, INSTALLER.split())
        self.assertNotIn("sgl-system-check", DISK)

    def test_missing_installer_tools(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for exe in ("lsblk", "findmnt", "mount", "umount", "dd", "sha256sum",
                        "cmp", "readlink", "stat", "ln"):
                fixture(root, "usr/bin/" + exe)
            for exe in ("chroot", "sfdisk", "blkid", "blockdev", "mkfs.vfat", "e2fsck", "resize2fs",
                        "switch_root"):
                fixture(root, "usr/sbin/" + exe)
            # Windows doesn't expose Unix executable bits on extensionless files.
            if os.name == "posix":
                run_hook(INSTALLER, root)
                (root / "usr/sbin/chroot").unlink()
            else:
                (root / "usr/bin/lsblk").unlink()
            with self.assertRaises(FileNotFoundError):
                run_hook(INSTALLER, root)

    def test_forbidden_features(self):
        with tempfile.TemporaryDirectory() as temp:
            for feature in ("debug-tweaks", "empty-root-password", "read-only-rootfs", "serial-autologin-root"):
                with self.subTest(feature=feature), self.assertRaisesRegex(ValueError, "local authentication"):
                    run_hook(DISK, Path(temp), feature)

    @unittest.skipUnless(os.name == "posix", "needs native Unix symlinks")
    def test_desktop_login_and_text_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for exe in ("Xorg", "xfce4-session", "xfce4-terminal", "startxfce4", "xfwm4", "xfce4-panel", "bash"):
                fixture(root, "usr/bin/" + exe)
            for name in ("etc/pam.d/lxdm", "usr/share/xsessions/xfce.desktop", "etc/passwd", "etc/group"):
                fixture(root, name)
            (root / "usr/sbin").mkdir()
            (root / "sbin").symlink_to("usr/sbin")
            (root / "usr/sbin/init").symlink_to("../lib/systemd/systemd")
            dm = fixture(root, "usr/lib/systemd/system/lxdm.service")
            settings = fixture(root, "etc/lxdm/lxdm.conf", "[base]\nautologin=root\nskip_password=1\n")
            template = fixture(root, "usr/lib/systemd/system/getty@.service")
            wants = root / "etc/systemd/system/getty.target.wants"
            wants.mkdir(parents=True)
            tty1 = wants / "getty@tty1.service"
            tty1.symlink_to(os.path.relpath(template, wants))
            run_hook(DESKTOP, root)
            self.assertFalse(tty1.is_symlink())
            self.assertTrue((wants / "getty@tty2.service").samefile(template))
            self.assertTrue((wants.parent / "display-manager.service").samefile(dm))
            self.assertEqual(settings.read_text(), "[base]\nsession=/usr/bin/startxfce4\n")

    @unittest.skipUnless(os.name == "posix", "needs native Unix symlinks")
    def test_writable_root_and_locked_login(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for exe in ("sbin/init", "bin/sh", "usr/sbin/agetty", "usr/sbin/useradd", "usr/sbin/fsck.ext4"):
                fixture(root, exe)
            for exe in ("passwd", "login"):
                binary = fixture(root, "usr/bin/" + exe + ".shadow")
                binary.with_name(exe).symlink_to(binary.name)
            fixture(root, "usr/lib/os-release", "ID=sgl\n")
            fixture(root, "etc/passwd", "root:x:0:0:root:/root:/bin/sh\n")
            shadow = fixture(root, "etc/shadow", "root:!:1:0:99999:7:::\n")
            fixture(root, "etc/securetty", "console\ntty1\n")
            template = fixture(root, "usr/lib/systemd/system/getty@.service", "ExecStart=/sbin/agetty %I\n")
            fstab = fixture(root, "etc/fstab", "/dev/root / auto defaults 1 1\nproc /proc proc defaults 0 0\n")
            run_hook(DISK, root)
            self.assertEqual(fstab.read_text(), "/dev/root / ext4 defaults,rw 0 1\nproc /proc proc defaults 0 0\n")
            self.assertTrue((root / "etc/systemd/system/getty.target.wants/getty@tty1.service").samefile(template))
            shadow.write_text("root:already-set:1:0:99999:7:::\n")
            with self.assertRaisesRegex(ValueError, "locked"):
                run_hook(DISK, root)


if __name__ == "__main__":
    unittest.main()
