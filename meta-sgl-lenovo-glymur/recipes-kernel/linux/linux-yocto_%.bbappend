# Strictly opt-in experimental performance/overclock lab kernel fragment.
# Remains a complete no-op unless SGL_PERF_LAB = "1" (set via kas/yoga-83qr-perf-lab.yml)
# and virtual/kernel is explicitly overridden from linux-dummy.
FILESEXTRAPATHS:prepend:yoga-83qr := "${@'${THISDIR}/files:' if d.getVar('SGL_PERF_LAB') == '1' else ''}"
SRC_URI:append:yoga-83qr = "${@' file://yoga-83qr-perf-lab.cfg' if d.getVar('SGL_PERF_LAB') == '1' else ''}"
