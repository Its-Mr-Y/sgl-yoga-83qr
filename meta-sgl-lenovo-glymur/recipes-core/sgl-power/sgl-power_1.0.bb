SUMMARY = "Power management CLI, systemd service, and udev rules for Lenovo Yoga 83QR"
LICENSE = "CLOSED"
COMPATIBLE_MACHINE = "^yoga-83qr$"
PACKAGE_ARCH = "${MACHINE_ARCH}"

FILESEXTRAPATHS:prepend := "${THISDIR}/../../../host/power:"
SRC_URI = " \
    file://sgl-power \
    file://sgl-power.service \
    file://90-sgl-power.rules \
"
S = "${WORKDIR}"

inherit systemd

SYSTEMD_PACKAGES = "${PN}"
SYSTEMD_SERVICE:${PN} = "sgl-power.service"
SYSTEMD_AUTO_ENABLE:${PN} = "enable"

do_install() {
    install -d ${D}${sbindir}
    install -m 0755 ${WORKDIR}/sgl-power ${D}${sbindir}/sgl-power

    install -d ${D}${systemd_system_unitdir}
    sed -e "s|/usr/local/sbin/sgl-power|${sbindir}/sgl-power|g" \
        ${WORKDIR}/sgl-power.service > ${D}${systemd_system_unitdir}/sgl-power.service
    chmod 0644 ${D}${systemd_system_unitdir}/sgl-power.service

    install -d ${D}${nonarch_base_libdir}/udev/rules.d
    sed -e "s|/usr/local/sbin/sgl-power|${sbindir}/sgl-power|g" \
        ${WORKDIR}/90-sgl-power.rules > ${D}${nonarch_base_libdir}/udev/rules.d/90-sgl-power.rules
    chmod 0644 ${D}${nonarch_base_libdir}/udev/rules.d/90-sgl-power.rules
}

FILES:${PN} = " \
    ${sbindir}/sgl-power \
    ${systemd_system_unitdir}/sgl-power.service \
    ${nonarch_base_libdir}/udev/rules.d/90-sgl-power.rules \
"
RDEPENDS:${PN} = "busybox"
