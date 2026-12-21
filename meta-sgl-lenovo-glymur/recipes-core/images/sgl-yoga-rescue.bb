# Keep the original SGL and architecture gates, external kernel, cpio.gz,
# empty features, no kernel modules and explicit package list.
require recipes-core/images/sgl-yoga-initramfs.bb

SUMMARY = "RAM-only installer preflight and rescue diagnostics for the 12-core Lenovo 83QR"
PACKAGE_INSTALL:remove = "sgl-yoga-init"
PACKAGE_INSTALL:append = " sgl-yoga-rescue-init"
IMAGE_ROOTFS_SIZE = "32768"

ROOTFS_POSTPROCESS_COMMAND:append = " sgl_yoga_rescue_check"
sgl_yoga_rescue_check() {
    grep -q 'SGL-83QR: RESCUE-PID1' "${IMAGE_ROOTFS}/init" || bbfatal "Wrong rescue PID 1"
    for tool in lsblk findmnt sha256sum; do
        test -e "${IMAGE_ROOTFS}${bindir}/$tool" || test -L "${IMAGE_ROOTFS}${bindir}/$tool" || bbfatal "Missing rescue tool $tool"
    done
    for account_file in passwd shadow; do
        f="${IMAGE_ROOTFS}${sysconfdir}/$account_file"
        if [ -f "$f" ] && grep -q '^root::' "$f"; then
            bbfatal "Empty root password in $account_file"
        fi
    done
}
