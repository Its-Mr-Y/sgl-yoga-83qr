SUMMARY = "VM-only init override for the 83QR SGL ext4 smoke test"
LICENSE = "CLOSED"
COMPATIBLE_MACHINE = "^yoga-83qr$"
PACKAGE_ARCH = "${MACHINE_ARCH}"
SRC_URI = "file://sgl-system-check"
S = "${WORKDIR}"

do_install() {
    install -d ${D}${sbindir}
    install -m 0755 ${WORKDIR}/sgl-system-check ${D}${sbindir}/sgl-system-check
}

FILES:${PN} = "${sbindir}/sgl-system-check"
RDEPENDS:${PN} = "busybox"
