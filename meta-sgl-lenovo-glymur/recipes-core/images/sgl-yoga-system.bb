# A standalone ext4 root for read-only VM validation with an external kernel.
# This image contains no disk partition table or EFI system partition.
IMAGE_FSTYPES = "ext4"
IMAGE_NAME_SUFFIX = ""
IMAGE_FEATURES = "read-only-rootfs"
KERNELDEPMODDEPEND = ""
KERNEL_DEPLOY_DEPEND = ""
USE_DEPMOD = "0"

require recipes-core/images/core-image-minimal.bb

SUMMARY = "Space Grade Linux base system payload for the 83QR project"
COMPATIBLE_MACHINE = "^yoga-83qr$"
IMAGE_INSTALL:append = " os-release sgl-system-check"
IMAGE_ROOTFS_SIZE = "131072"
NO_RECOMMENDATIONS = "1"
PACKAGE_EXCLUDE = "kernel kernel-image-* kernel-modules kernel-module-* grub-efi"

# Validate the resolved root, including absolute links under usrmerge.
ROOTFS_POSTPROCESS_COMMAND:append = " sgl_system_check_rootfs"
python sgl_system_check_rootfs() {
    import os
    import oe.path
    import stat

    expected = {"DISTRO": "sgl", "MACHINE": "yoga-83qr", "TARGET_ARCH": "aarch64",
                "INIT_MANAGER": "systemd", "PREFERRED_PROVIDER_virtual/kernel": "linux-dummy"}
    for var, value in expected.items():
        if d.getVar(var) != value:
            bb.fatal("Expected %s=%s for the SGL system payload" % (var, value))
    if set(d.getVar("IMAGE_FEATURES").split()) != {"read-only-rootfs"}:
        bb.fatal("Unexpected system image features")
    if "efi" in d.getVar("MACHINE_FEATURES").split():
        bb.fatal("Use kas/yoga-83qr-system.yml to keep the kernel and EFI loader external")

    root = d.getVar("IMAGE_ROOTFS")
    def resolve(path):
        return oe.path.realpath(os.path.join(root, path), root)

    for path in ("sbin/init", "bin/sh", "usr/sbin/sgl-system-check"):
        mode = os.stat(resolve(path)).st_mode
        if not stat.S_ISREG(mode) or not (mode & 0o111):
            bb.fatal("Missing executable /%s" % path)
    with open(resolve("usr/lib/os-release")) as stream:
        if "ID=sgl" not in stream.read().splitlines():
            bb.fatal("Missing SGL operating system identifier")

    has_shadow = os.path.lexists(os.path.join(root, "etc/shadow"))
    for account in ("etc/passwd", "etc/shadow"):
        if account == "etc/shadow" and not has_shadow:
            continue
        with open(resolve(account)) as stream:
            fields = [line.split(":")[1] for line in stream if line.startswith("root:")]
        if len(fields) != 1 or not (fields[0].startswith(("!", "*")) or
                                    (account == "etc/passwd" and has_shadow and fields[0] == "x")):
            bb.fatal("Root must be locked in the test system image")
    for rel in ("boot", "usr/lib/modules"):
        for directory, _, names in os.walk(os.path.join(root, rel)):
            if any(n.startswith(("Image", "vmlinuz", "bzImage")) or
                   n.endswith(".ko") or ".ko." in n for n in names):
                bb.fatal("Unexpected kernel or modules in SGL system payload")
}
