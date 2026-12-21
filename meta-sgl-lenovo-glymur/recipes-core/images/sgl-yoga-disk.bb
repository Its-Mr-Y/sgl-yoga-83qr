# A writable root filesystem only. The installer provides the kernel, DTB
# and loader separately. The boot initramfs verifies the GPT name and root marker.
IMAGE_FSTYPES = "ext4"
IMAGE_NAME_SUFFIX = ""
IMAGE_FEATURES = ""
KERNELDEPMODDEPEND = ""
KERNEL_DEPLOY_DEPEND = ""
USE_DEPMOD = "0"

require recipes-core/images/core-image-minimal.bb

SUMMARY = "Persistent SGL base system for the Lenovo Yoga 83QR"
COMPATIBLE_MACHINE = "^yoga-83qr$"
IMAGE_INSTALL:append = " os-release shadow shadow-base util-linux-agetty e2fsprogs-e2fsck"
IMAGE_ROOTFS_SIZE = "131072"
NO_RECOMMENDATIONS = "1"
PACKAGE_EXCLUDE = "kernel kernel-image-* kernel-modules kernel-module-* grub-efi"
SYSTEMD_DEFAULT_TARGET:pn-sgl-yoga-disk = "multi-user.target"

# User setup occurs interactively in the installed root. No account in this
# payload has a preset password. Keep the stock systemd login prompt on tty1.
ROOTFS_POSTPROCESS_COMMAND:append = " sgl_yoga_disk_prepare"
python sgl_yoga_disk_prepare() {
    import os
    import oe.path
    from pathlib import Path

    expected = {"DISTRO": "sgl", "MACHINE": "yoga-83qr", "TARGET_ARCH": "aarch64",
                "INIT_MANAGER": "systemd", "PREFERRED_PROVIDER_virtual/kernel": "linux-dummy"}
    for key, value in expected.items():
        if d.getVar(key) != value:
            bb.fatal("Expected %s=%s for the SGL disk image" % (key, value))
    if "efi" in d.getVar("MACHINE_FEATURES").split():
        bb.fatal("Use the install profile to keep the EFI loader and kernel external")
    forbidden = {"read-only-rootfs", "stateless-rootfs", "debug-tweaks", "serial-autologin-root",
                 "empty-root-password", "allow-empty-password", "allow-root-login"}
    if forbidden.intersection(d.getVar("IMAGE_FEATURES").split()):
        bb.fatal("The installed root must be writable and require local authentication")

    root = d.getVar("IMAGE_ROOTFS")
    def resolve(path):
        return Path(oe.path.realpath(os.path.join(root, path), root))

    for path in ("sbin/init", "bin/sh", "usr/sbin/agetty", "usr/sbin/useradd",
                 "usr/bin/passwd", "usr/bin/login", "usr/sbin/fsck.ext4"):
        exe = resolve(path)
        if not exe.is_file() or not (exe.stat().st_mode & 0o111):
            bb.fatal("Missing executable /%s" % path)
        if path in ("usr/bin/passwd", "usr/bin/login") and not exe.name.endswith(".shadow"):
            bb.fatal("Shadow must provide /%s" % path)
    if "ID=sgl" not in resolve("usr/lib/os-release").read_text().splitlines():
        bb.fatal("Missing SGL system identification")
    for name in ("passwd", "shadow"):
        users = [line.split(":") for line in resolve("etc/" + name).read_text().splitlines()]
        passwords = [user[1] for user in users if user[0] == "root"]
        if len(passwords) != 1 or any(not user[1] for user in users):
            bb.fatal("Missing root account or empty password in /etc/%s" % name)
        if (name == "passwd" and passwords[0] != "x") or (
                name == "shadow" and not passwords[0].startswith(("!", "*"))):
            bb.fatal("Root must be locked in the unconfigured image")
    if "tty1" not in resolve("etc/securetty").read_text().splitlines():
        bb.fatal("Missing local console in /etc/securetty")

    template = resolve("usr/lib/systemd/system/getty@.service")
    if "--autologin" in template.read_text():
        bb.fatal("Unexpected automatic login on the local terminal")
    wants = Path(root) / "etc/systemd/system/getty.target.wants"
    wants.mkdir(parents=True, exist_ok=True)
    tty = wants / "getty@tty1.service"
    if not os.path.lexists(tty):
        tty.symlink_to(os.path.relpath(template, wants))
    if resolve("etc/systemd/system/getty.target.wants/getty@tty1.service") != template:
        bb.fatal("Unexpected tty1 login service")

    # Retain the OE proc, devpts and tmpfs entries. /dev/root refers to the
    # root already selected by Linux, independent of the target device name.
    fstab = resolve("etc/fstab")
    lines = fstab.read_text().splitlines()
    roots = [i for i, line in enumerate(lines) if line.split()[:2] == ["/dev/root", "/"]]
    if len(roots) != 1:
        bb.fatal("Expected one OE /dev/root fstab entry")
    lines[roots[0]] = "/dev/root / ext4 defaults,rw 0 1"
    fstab.write_text("\n".join(lines) + "\n")
}
