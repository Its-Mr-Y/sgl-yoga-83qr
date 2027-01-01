SUMMARY = "ALSA UCM2 profiles for Lenovo Yoga Slim 7x Gen 11 (83QR)"
DESCRIPTION = "Installs speaker-safe quad WSA8845, 4-DMIC, and USB-C/DisplayPort ALSA Use Case Manager (UCM2) configuration files for GLYMUR-LENOVO-Yoga-Slim7x."
LICENSE = "CLOSED"
COMPATIBLE_MACHINE = "^yoga-83qr$"
PACKAGE_ARCH = "${MACHINE_ARCH}"

FILESEXTRAPATHS:prepend := "${THISDIR}/../../../host/audio:"
SRC_URI = " \
    file://ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/Lenovo-Yoga-Slim7x-Gen11.conf \
    file://ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/HiFi.conf \
"
S = "${WORKDIR}"

UCM2_CARD_DIR = "${datadir}/alsa/ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11"
UCM2_CONFD_DIR = "${datadir}/alsa/ucm2/conf.d/glymur"

do_install() {
    install -d ${D}${UCM2_CARD_DIR}
    install -m 0644 \
        ${WORKDIR}/ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/Lenovo-Yoga-Slim7x-Gen11.conf \
        ${D}${UCM2_CARD_DIR}/Lenovo-Yoga-Slim7x-Gen11.conf
    install -m 0644 \
        ${WORKDIR}/ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/HiFi.conf \
        ${D}${UCM2_CARD_DIR}/HiFi.conf

    install -d ${D}${UCM2_CONFD_DIR}
    ln -sfn ../../Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/Lenovo-Yoga-Slim7x-Gen11.conf \
        ${D}${UCM2_CONFD_DIR}/GLYMUR-LENOVO-Yoga-Slim7x.conf
    ln -sfn ../../Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/Lenovo-Yoga-Slim7x-Gen11.conf \
        ${D}${UCM2_CONFD_DIR}/LENOVO-83QR-YogaSlim714Q8Y11-LNVNB161216.conf
}

FILES:${PN} = " \
    ${UCM2_CARD_DIR}/Lenovo-Yoga-Slim7x-Gen11.conf \
    ${UCM2_CARD_DIR}/HiFi.conf \
    ${UCM2_CONFD_DIR}/GLYMUR-LENOVO-Yoga-Slim7x.conf \
    ${UCM2_CONFD_DIR}/LENOVO-83QR-YogaSlim714Q8Y11-LNVNB161216.conf \
"
RDEPENDS:${PN} = "alsa-ucm-conf"
