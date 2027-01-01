"""Experimental 12-core 83QR board variant based on the pinned Linux 7.4 tree."""
from pathlib import Path
import subprocess as sp

BOARD = "lenovo,yoga-slim7x-gen11"
SOC = "qcom,mahua"
DTS = "mahua-lenovo-yoga-slim7x"
# The third cluster is absent. Same PMIC omissions as Linux v7.4 mahua-crd
# and mahua-lenovo-thinkpad-t14s-gen7-lcd. Retain the Yoga-specific wiring.
OMIT = ("pmcx0102_d_e0", "pmcx0102_d0_thermal", "pmh0104_i_e0",
        "pmh0104_i0_thermal", "pmh0104_j_e0", "pmh0104_j0_thermal")


def check(ok, why):
    if not ok:
        raise ValueError(why)


def adapt(text, host_only_usb=False, disable_undriven_av1ecc=False):
    removals = "".join(f"/delete-node/ &{label};\n" for label in OMIT)
    edits = [
        ('#include "glymur.dtsi"', '#include "mahua.dtsi"'),
        ('\n/ {\n', '\n' + removals + '\n/ {\n'),
        ('model = "Lenovo Yoga Slim 7x Gen 11";',
         'model = "Lenovo Yoga Slim 7x Gen 11 (83QR X2E-80-100 Mahua)";'),
        (f'compatible = "{BOARD}", "qcom,glymur";', f'compatible = "{BOARD}", "{SOC}";'),
    ]
    for old, new in edits:
        check(text.count(old) == 1, f"Unexpected Yoga DTS around {old.strip()}")
        text = text.replace(old, new)
    if host_only_usb:
        # Host-only DWC3 (CONFIG_USB_DWC3_HOST=y, CONFIG_USB_GADGET=n) does not
        # register a usb_role_switch; deleting usb-role-switch on usb_0..2 lets
        # ucsi_glink complete PPM init cleanly instead of timing out on -EPROBE_DEFER.
        text += (
            "\n&usb_0 { /delete-property/ usb-role-switch; dr_mode = \"host\"; };\n"
            "&usb_1 { /delete-property/ usb-role-switch; dr_mode = \"host\"; };\n"
            "&usb_2 { /delete-property/ usb-role-switch; dr_mode = \"host\"; };\n"
        )
    if disable_undriven_av1ecc:
        # Upstream v7.4 has no glymur av1ecc clock driver; disabling the un-driven
        # 15220000.clock-controller node clears gcc-glymur and qcom-rpmhpd sync_state() stalls.
        text += "\n&av1ecc { status = \"disabled\"; };\n"
    return text


def audit(dtb):
    def get(*args):
        return sp.check_output(["fdtget", *args], text=True).split()

    def children(path):
        return set(get("-l", dtb, path))

    check(get("-t", "s", dtb, "/", "compatible") == [BOARD, SOC], "Unexpected board or SoC")
    cpus = {n for n in children("/cpus") if n.startswith("cpu@")}
    expected = {f"cpu@{(c << 16) + (i << 8):x}" for c in range(2) for i in range(6)}
    check(cpus == expected, "Expected 12 CPU nodes for X2E-80-100")
    check(children("/cpus/cpu-map") == {"cluster0", "cluster1"}, "Wrong CPU map")
    for c in range(2):
        check(children(f"/cpus/cpu-map/cluster{c}") == {f"core{i}" for i in range(6)},
              "Expected 6 cores per cluster")
    pmics = children("/soc@0/arbiter@c400000/spmi@c426000")
    check(not pmics.intersection({"pmic@3", "pmic@8", "pmic@9"}), "Unexpected cluster 2 PMIC")
    check("pmic@2" in pmics, "Shared PMIC missing")
    gpio = get("-t", "u", dtb, "/soc@0/pinctrl@f100000", "gpio-reserved-ranges")
    check(list(map(int, gpio)) == [4, 4, 10, 2, 44, 4, 65, 1], "Reserved GPIOs changed")
    print("83QR Mahua DTB checked: 2 x 6 CPUs, PMIC exclusions, reserved GPIOs including EC reset")


def build(v1, stage):
    src = v1["SRC"]
    board = v1["BOARD"]
    check(v1["sha"](board) == v1["BOARD_SHA"], "Wrong Yoga board source")
    qcom = src / "arch/arm64/boot/dts/qcom"
    # Cross-check the PMIC omissions against both pinned upstream Mahua designs.
    for name in ("mahua-crd.dts", "mahua-lenovo-thinkpad-t14s-gen7-lcd.dts"):
        reference = (qcom / name).read_text()
        check(all(f"/delete-node/ &{label};" in reference for label in OMIT),
              f"Unexpected PMIC definitions in {name}")
    source = stage / (DTS + ".dts")
    source.write_text(adapt(board.read_text()))
    pp = stage / "board.dts.preprocessed"
    dtb = stage / (DTS + ".dtb")
    sp.run(["gcc", "-E", "-nostdinc", "-I", qcom, "-I", src / "scripts/dtc/include-prefixes",
            "-I", src / "include", "-undef", "-D__DTS__", "-x", "assembler-with-cpp",
            source, "-o", pp], check=True)
    sp.run([v1["OBJ"] / "scripts/dtc/dtc", "-I", "dts", "-O", "dtb", "-b", "0",
            "-i", qcom, "-o", dtb, pp], check=True)
    audit(dtb)
    return dtb
