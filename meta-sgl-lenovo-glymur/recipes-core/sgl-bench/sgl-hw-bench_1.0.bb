SUMMARY = "Hardware telemetry and benchmark suite for the Lenovo Yoga 83QR"
DESCRIPTION = "Zero-dependency Python 3 hardware telemetry collector, microbenchmark runner, \
verifier, and snapshot comparison tool for the Lenovo Yoga Slim 7x Gen 11 (83QR / Mahua)."
LICENSE = "CLOSED"
COMPATIBLE_MACHINE = "^yoga-83qr$"
PACKAGE_ARCH = "${MACHINE_ARCH}"

FILESEXTRAPATHS:prepend := "${THISDIR}/../../../host/bench:"

SRC_URI = " \
    file://sgl-hw-bench \
    file://sgl-bench-compare.py \
"

S = "${WORKDIR}"

do_configure[noexec] = "1"
do_compile[noexec] = "1"

do_install() {
    install -d ${D}${bindir}
    install -m 0755 ${WORKDIR}/sgl-hw-bench ${D}${bindir}/sgl-hw-bench
    install -m 0755 ${WORKDIR}/sgl-bench-compare.py ${D}${bindir}/sgl-bench-compare.py
    ln -sf sgl-bench-compare.py ${D}${bindir}/sgl-bench-compare
}

FILES:${PN} = " \
    ${bindir}/sgl-hw-bench \
    ${bindir}/sgl-bench-compare \
    ${bindir}/sgl-bench-compare.py \
"

RDEPENDS:${PN} = "python3-core python3-modules"
