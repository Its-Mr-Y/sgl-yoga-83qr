# The unbundled cpio boots the existing rescue /init. A separate packaging
# step supplies the installer entry point and validated disk payload.
require recipes-core/images/sgl-yoga-rescue.bb

SUMMARY = "SGL installer initramfs tools for the Lenovo Yoga 83QR"
IMAGE_ROOTFS_SIZE = "65536"

# OE-Core Scarthgap packages dd, sha256sum and chroot together in coreutils.
PACKAGE_INSTALL:append = " \
    coreutils dosfstools e2fsprogs-e2fsck e2fsprogs-resize2fs \
    util-linux-blkid util-linux-blockdev util-linux-lsblk util-linux-sfdisk \
    util-linux-mount util-linux-umount \
"

ROOTFS_POSTPROCESS_COMMAND:append = " sgl_yoga_installer_check"
python sgl_yoga_installer_check() {
    import os
    import oe.path
    import stat

    root = d.getVar("IMAGE_ROOTFS")
    tools = {"usr/bin": ("lsblk", "findmnt", "mount", "umount", "dd", "sha256sum",
                         "cmp", "readlink", "stat", "ln"),
             "usr/sbin": ("chroot", "sfdisk", "blkid", "blockdev", "mkfs.vfat",
                          "e2fsck", "resize2fs", "switch_root")}
    for directory, commands in tools.items():
        for command in commands:
            path = oe.path.realpath(os.path.join(root, directory, command), root)
            mode = os.stat(path).st_mode
            if not stat.S_ISREG(mode) or not (mode & 0o111):
                bb.fatal("Missing installer executable /%s/%s" % (directory, command))
}
