SUMMARY = "Mission-readiness hardware and RT verification tool for the 83QR SGL workstation"
LICENSE = "CLOSED"
COMPATIBLE_MACHINE = "^yoga-83qr$"
PACKAGE_ARCH = "${MACHINE_ARCH}"
SRC_URI = "file://sgl-mission-check"
S = "${WORKDIR}"

do_install() {
    install -d ${D}${sbindir}
    install -m 0755 ${WORKDIR}/sgl-mission-check ${D}${sbindir}/sgl-mission-check
}

FILES:${PN} = "${sbindir}/sgl-mission-check"
RDEPENDS:${PN} = "busybox"
