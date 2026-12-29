SUMMARY = "Triple USB-C External Display Orchestrator and 0RB1T Orbital Research Workstation Tools"
LICENSE = "BSD-3-Clause"
LIC_FILES_CHKSUM = "file://${COMMON_LICENSE_DIR}/BSD-3-Clause;md5=550794465ba0ec5312d6919e203a55f9"
COMPATIBLE_MACHINE = "^yoga-83qr$"
PACKAGE_ARCH = "${MACHINE_ARCH}"

THISDIR_ROOT := "${@os.path.abspath(os.path.join(d.getVar('THISDIR'), '../../../..'))}"
FILESEXTRAPATHS:prepend := "${THISDIR_ROOT}/host/orbit-workstation:"

SRC_URI = " \
    file://sgl-triple-display \
    file://sgl-orbit-workstation \
    file://sgl-0rb1t-bridge.py \
    file://sgl-orbit-workstation.desktop \
    file://95-sgl-triple-display.rules \
"

S = "${WORKDIR}"

do_install() {
    install -d ${D}${bindir}
    install -m 0755 ${WORKDIR}/sgl-triple-display ${D}${bindir}/sgl-triple-display
    install -m 0755 ${WORKDIR}/sgl-orbit-workstation ${D}${bindir}/sgl-orbit-workstation
    install -m 0755 ${WORKDIR}/sgl-0rb1t-bridge.py ${D}${bindir}/sgl-0rb1t-bridge.py

    install -d ${D}${datadir}/applications
    install -m 0644 ${WORKDIR}/sgl-orbit-workstation.desktop ${D}${datadir}/applications/

    install -d ${D}${sysconfdir}/udev/rules.d
    install -m 0644 ${WORKDIR}/95-sgl-triple-display.rules ${D}${sysconfdir}/udev/rules.d/
}

FILES:${PN} = " \
    ${bindir}/sgl-triple-display \
    ${bindir}/sgl-orbit-workstation \
    ${bindir}/sgl-0rb1t-bridge.py \
    ${datadir}/applications/sgl-orbit-workstation.desktop \
    ${sysconfdir}/udev/rules.d/95-sgl-triple-display.rules \
"
RDEPENDS:${PN} = "python3-core"
