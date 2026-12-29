SUMMARY = "Space Grade Linux Flight Computer Telemetry Supervisor, Cockpit and Black-Box Harvester"
LICENSE = "BSD-3-Clause"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/BSD-3-Clause;md5=550794465ba0ec5312d6919e203a55f9"
COMPATIBLE_MACHINE = "^yoga-83qr$"
PACKAGE_ARCH = "${MACHINE_ARCH}"

inherit systemd

THISDIR_ROOT := "${@os.path.abspath(os.path.join(d.getVar('THISDIR'), '../../../..'))}"
FILESEXTRAPATHS:prepend := "${THISDIR_ROOT}/host/flight-computer:"

SRC_URI = " \
    file://sgl-flight-cockpit \
    file://sgl-flight-supervisor.service \
    file://sgl-pstore-harvest.service \
"

S = "${WORKDIR}"

SYSTEMD_SERVICE:${PN} = "sgl-flight-supervisor.service sgl-pstore-harvest.service"
SYSTEMD_AUTO_ENABLE:${PN} = "disable"

do_install() {
    install -d ${D}${bindir}
    install -m 0755 ${WORKDIR}/sgl-flight-cockpit ${D}${bindir}/sgl-flight-cockpit

    install -d ${D}${systemd_system_unitdir}
    install -m 0644 ${WORKDIR}/sgl-flight-supervisor.service ${D}${systemd_system_unitdir}/
    install -m 0644 ${WORKDIR}/sgl-pstore-harvest.service ${D}${systemd_system_unitdir}/
}

FILES:${PN} = " \
    ${bindir}/sgl-flight-cockpit \
    ${systemd_system_unitdir}/sgl-flight-supervisor.service \
    ${systemd_system_unitdir}/sgl-pstore-harvest.service \
"
RDEPENDS:${PN} = "python3-core"
