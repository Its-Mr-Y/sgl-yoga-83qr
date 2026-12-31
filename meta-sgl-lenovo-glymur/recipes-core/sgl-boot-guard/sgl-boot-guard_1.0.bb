SUMMARY = "Dual-slot A/B boot confirmation guard and QCOM_WDT CLI for Yoga 83QR"
DESCRIPTION = "Installs sgl-boot-confirm, sgl-slot-ctl, and sgl-boot-confirm.service to verify root mount, systemd health, and ESP A/B slot payloads before confirming /SGL/ABSTATE.BIN and managing QCOM_WDT (/dev/watchdog0)."
LICENSE = "CLOSED"
COMPATIBLE_MACHINE = "^yoga-83qr$"
PACKAGE_ARCH = "${MACHINE_ARCH}"

FILESEXTRAPATHS:prepend := "${THISDIR}/../../../host/boot-guard:"
SRC_URI = " \
    file://sgl-boot-confirm \
    file://sgl-slot-ctl \
    file://sgl-boot-confirm.service \
"

S = "${WORKDIR}"

inherit systemd

SYSTEMD_SERVICE:${PN} = "sgl-boot-confirm.service"
SYSTEMD_AUTO_ENABLE:${PN} = "enable"

do_configure[noexec] = "1"
do_compile[noexec] = "1"

do_install() {
    install -d ${D}${prefix}/local/sbin ${D}${sbindir} ${D}${systemd_system_unitdir}
    install -d -m 0700 ${D}${localstatedir}/lib/sgl-boot-guard

    install -m 0755 ${WORKDIR}/sgl-boot-confirm ${D}${prefix}/local/sbin/sgl-boot-confirm
    install -m 0755 ${WORKDIR}/sgl-slot-ctl ${D}${prefix}/local/sbin/sgl-slot-ctl

    ln -s ${prefix}/local/sbin/sgl-boot-confirm ${D}${sbindir}/sgl-boot-confirm
    ln -s ${prefix}/local/sbin/sgl-slot-ctl ${D}${sbindir}/sgl-slot-ctl

    install -m 0644 ${WORKDIR}/sgl-boot-confirm.service ${D}${systemd_system_unitdir}/sgl-boot-confirm.service
}

FILES:${PN} = " \
    ${prefix}/local/sbin/sgl-boot-confirm \
    ${prefix}/local/sbin/sgl-slot-ctl \
    ${sbindir}/sgl-boot-confirm \
    ${sbindir}/sgl-slot-ctl \
    ${systemd_system_unitdir}/sgl-boot-confirm.service \
    ${localstatedir}/lib/sgl-boot-guard \
"

RDEPENDS:${PN} = " \
    busybox \
    coreutils \
    systemd \
    util-linux-blkid \
    util-linux-mount \
    util-linux-umount \
"
