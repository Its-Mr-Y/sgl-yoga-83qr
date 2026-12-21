SUMMARY = "Early userspace for the Lenovo 83QR boot trial"
LICENSE = "CLOSED"
COMPATIBLE_MACHINE = "^yoga-83qr$"
PACKAGE_ARCH = "${MACHINE_ARCH}"
SRC_URI = "file://init"
S = "${WORKDIR}"

do_install() {
    install -m 0755 ${WORKDIR}/init ${D}/init
    # The kernel opens this before the initramfs can mount devtmpfs.
    install -d ${D}/dev
    mknod -m 0600 ${D}/dev/console c 5 1
}

FILES:${PN} = "/init /dev/console"
RDEPENDS:${PN} = "busybox"
