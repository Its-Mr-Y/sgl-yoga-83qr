SUMMARY = "Space Grade Linux removable boot environment for the Lenovo 83QR"
LICENSE = "MIT"
COMPATIBLE_MACHINE = "^yoga-83qr$"

# An explicit list prevents the normal disk boot services, installer
# modules and packagegroup-core-boot from entering this RAM filesystem.
PACKAGE_INSTALL = "sgl-yoga-init busybox base-files base-passwd os-release ${ROOTFS_BOOTSTRAP_INSTALL}"
NO_RECOMMENDATIONS = "1"
PACKAGE_EXCLUDE = "kernel-image-* kernel-modules"
IMAGE_FEATURES = ""
IMAGE_LINGUAS = ""
IMAGE_NAME_SUFFIX = ""
IMAGE_FSTYPES = "cpio.gz"

# The kernel and DTB are built together outside BitBake. This image has
# no modules and cannot run depmod against a dummy kernel's empty ABI.
KERNELDEPMODDEPEND = ""
KERNEL_DEPLOY_DEPEND = ""
USE_DEPMOD = "0"

inherit core-image

IMAGE_ROOTFS_SIZE = "8192"
IMAGE_ROOTFS_EXTRA_SPACE = "0"

# Catch accidental fallback to another distro, a QEMU machine, or a
# filesystem with no PID 1 before BitBake creates the deploy artifact.
ROOTFS_POSTPROCESS_COMMAND:append = " sgl_yoga_check_rootfs"
sgl_yoga_check_rootfs() {
    test "${DISTRO}" = "sgl" || bbfatal "Expected DISTRO=sgl"
    test "${MACHINE}" = "yoga-83qr" || bbfatal "Expected MACHINE=yoga-83qr"
    test "${TARGET_ARCH}" = "aarch64" || bbfatal "Expected an AArch64 userspace"
    test -z "${IMAGE_FEATURES}" || bbfatal "The trial image must have no extra image features"
    grep -qx 'ID=sgl' "${IMAGE_ROOTFS}${nonarch_libdir}/os-release" || bbfatal "Missing SGL identification"
    test -x "${IMAGE_ROOTFS}/init" || bbfatal "Missing executable /init"
    test -c "${IMAGE_ROOTFS}/dev/console" || bbfatal "Missing /dev/console"
}
