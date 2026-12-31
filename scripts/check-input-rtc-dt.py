#!/usr/bin/env python3
"""Validate a compiled Mahua 83QR DTB for RTC, lid/privacy GPIO, LED, and I2C HID nodes."""
import argparse
from pathlib import Path
import runpy
import struct
import sys

_BASE_AUDIT = runpy.run_path(str(Path(__file__).with_name("audit-v12.py")))
nodes = _BASE_AUDIT["nodes"]
require = _BASE_AUDIT["require"]

TLMM = "/soc@0/pinctrl@f100000"
GPIO_KEYS = "/gpio-keys"
LEDS = "/leds"
I2C0 = "/soc@0/geniqup@bc0000/i2c@b80000"
I2C8 = "/soc@0/geniqup@ac0000/i2c@a80000"
PMK8850 = "/soc@0/arbiter@c400000/spmi@c426000/pmic@0"
PMK8850_RTC = f"{PMK8850}/rtc@6100"
PMK8850_SDAM2 = f"{PMK8850}/nvram@7100"

GPIO_ACTIVE_HIGH = 0
GPIO_ACTIVE_LOW = 1
IRQ_TYPE_LEVEL_LOW = 8
EV_SW = 5
SW_LID = 0
SW_CAMERA_LENS_COVER = 9
EV_ACT_DEASSERTED = 2
LED_COLOR_ID_WHITE = 0
RESERVED_GPIO_EC_RESET = (65, 1)


def u32_cells(raw: bytes, desc: str) -> tuple[int, ...]:
    """Unpack a big-endian 32-bit cell array from a DTB property."""
    require(len(raw) > 0 and len(raw) % 4 == 0, f"invalid 32-bit cell array for {desc}")
    return struct.unpack(f">{len(raw) // 4}I", raw)


def u32(raw: bytes, desc: str) -> int:
    """Unpack a single big-endian 32-bit cell from a DTB property."""
    cells = u32_cells(raw, desc)
    require(len(cells) == 1, f"expected single u32 for {desc}, got {len(cells)} cells")
    return cells[0]


def is_enabled(node: dict[str, bytes]) -> bool:
    """Return True when a DT node is enabled (status omitted, 'okay', or 'ok')."""
    return node.get("status", b"okay\0") in (b"okay\0", b"ok\0")


def node_at(props: dict[str, dict[str, bytes]], path: str) -> dict[str, bytes]:
    """Return the property dict at a DT path or raise ValueError."""
    require(path in props, f"missing DT node {path}")
    return props[path]


def check_pinctrl_ref(
    props: dict[str, dict[str, bytes]],
    consumer_path: str,
    state_path: str,
    expected_pins: bytes | None = None,
) -> None:
    """Verify consumer pinctrl-0 references the expected TLMM pinctrl state."""
    consumer = node_at(props, consumer_path)
    state = node_at(props, state_path)
    require("phandle" in state, f"missing phandle on {state_path}")
    state_ph = u32(state["phandle"], f"{state_path}/phandle")
    pinctrl_0 = u32_cells(consumer.get("pinctrl-0", b""), f"{consumer_path}/pinctrl-0")
    require(state_ph in pinctrl_0, f"{consumer_path} pinctrl-0 does not reference {state_path}")
    if expected_pins is not None:
        require(state.get("pins") == expected_pins, f"unexpected pins on {state_path}")
        require(state.get("function") == b"gpio\0", f"unexpected function on {state_path}")


def check_gpio_keys(props: dict[str, dict[str, bytes]], tlmm_ph: int) -> None:
    """Verify switch-lid (TLMM 92) and switch-camera-privacy (TLMM 99)."""
    parent = node_at(props, GPIO_KEYS)
    require(is_enabled(parent), f"{GPIO_KEYS} is disabled")
    require(parent.get("compatible") == b"gpio-keys\0", f"unexpected compatible on {GPIO_KEYS}")

    check_pinctrl_ref(props, GPIO_KEYS, f"{TLMM}/hall-int-n-state", b"gpio92\0")
    cam_state_path = f"{TLMM}/cam-privacy-default-state"
    check_pinctrl_ref(props, GPIO_KEYS, cam_state_path, b"gpio99\0")
    require("bias-pull-up" in props[cam_state_path], f"missing bias-pull-up on {cam_state_path}")

    lid_path = f"{GPIO_KEYS}/switch-lid"
    lid = node_at(props, lid_path)
    require(is_enabled(lid), f"{lid_path} is disabled")
    require(u32_cells(lid.get("gpios", b""), f"{lid_path}/gpios") == (tlmm_ph, 92, GPIO_ACTIVE_LOW),
            f"{lid_path} must use TLMM 92 GPIO_ACTIVE_LOW")
    require(u32(lid.get("linux,input-type", b""), f"{lid_path}/linux,input-type") == EV_SW,
            f"{lid_path} must report EV_SW")
    require(u32(lid.get("linux,code", b""), f"{lid_path}/linux,code") == SW_LID,
            f"{lid_path} must report SW_LID")
    require("wakeup-source" in lid, f"{lid_path} missing wakeup-source")
    require(u32(lid.get("wakeup-event-action", b""), f"{lid_path}/wakeup-event-action") == EV_ACT_DEASSERTED,
            f"{lid_path} must wake only on EV_ACT_DEASSERTED")
    require(u32(lid.get("debounce-interval", b""), f"{lid_path}/debounce-interval") == 15,
            f"{lid_path} must set debounce-interval = <15>")

    cam_path = f"{GPIO_KEYS}/switch-camera-privacy"
    cam = node_at(props, cam_path)
    require(is_enabled(cam), f"{cam_path} is disabled")
    require(u32_cells(cam.get("gpios", b""), f"{cam_path}/gpios") == (tlmm_ph, 99, GPIO_ACTIVE_LOW),
            f"{cam_path} must use TLMM 99 GPIO_ACTIVE_LOW")
    require(u32(cam.get("linux,input-type", b""), f"{cam_path}/linux,input-type") == EV_SW,
            f"{cam_path} must report EV_SW")
    require(u32(cam.get("linux,code", b""), f"{cam_path}/linux,code") == SW_CAMERA_LENS_COVER,
            f"{cam_path} must report SW_CAMERA_LENS_COVER")
    require("wakeup-source" not in cam, f"{cam_path} must not set wakeup-source")
    require(u32(cam.get("debounce-interval", b""), f"{cam_path}/debounce-interval") == 15,
            f"{cam_path} must set debounce-interval = <15>")


def check_privacy_led(props: dict[str, dict[str, bytes]], tlmm_ph: int) -> None:
    """Verify privacy-led (TLMM 111) under /leds."""
    parent = node_at(props, LEDS)
    require(is_enabled(parent), f"{LEDS} is disabled")
    require(parent.get("compatible") == b"gpio-leds\0", f"unexpected compatible on {LEDS}")
    check_pinctrl_ref(props, LEDS, f"{TLMM}/cam-indicator-en-state", b"gpio111\0")

    led_path = f"{LEDS}/privacy-led"
    led = node_at(props, led_path)
    require(is_enabled(led), f"{led_path} is disabled")
    require(u32_cells(led.get("gpios", b""), f"{led_path}/gpios") == (tlmm_ph, 111, GPIO_ACTIVE_HIGH),
            f"{led_path} must use TLMM 111 GPIO_ACTIVE_HIGH")
    require(led.get("function") == b"indicator\0", f"{led_path} must have function = 'indicator'")
    require(u32(led.get("color", b""), f"{led_path}/color") == LED_COLOR_ID_WHITE,
            f"{led_path} must use LED_COLOR_ID_WHITE")
    require(led.get("default-state") == b"off\0", f"{led_path} must default to 'off'")


def check_i2c_hid_device(
    props: dict[str, dict[str, bytes]],
    tlmm_ph: int,
    spec: dict[str, object],
) -> None:
    """Verify an I2C HID device node, its parent bus, IRQ, wakeup policy, and pinctrl."""
    bus_path = str(spec["bus"])
    bus = node_at(props, bus_path)
    require(is_enabled(bus), f"I2C bus {bus_path} is disabled")
    require(bus.get("compatible") == b"qcom,geni-i2c\0", f"unexpected compatible on {bus_path}")
    require(u32(bus.get("clock-frequency", b""), f"{bus_path}/clock-frequency") == 400000,
            f"{bus_path} must run at 400 kHz")

    dev_path = f"{bus_path}/{spec['name']}"
    dev = node_at(props, dev_path)
    require(is_enabled(dev), f"{dev_path} is disabled")
    require(dev.get("compatible") == b"hid-over-i2c\0", f"unexpected compatible on {dev_path}")
    require(u32(dev.get("reg", b""), f"{dev_path}/reg") == spec["reg"], f"unexpected reg on {dev_path}")
    require(u32(dev.get("hid-descr-addr", b""), f"{dev_path}/hid-descr-addr") == spec["hid_descr"],
            f"unexpected hid-descr-addr on {dev_path}")
    require(u32_cells(dev.get("interrupts-extended", b""), f"{dev_path}/interrupts-extended")
            == (tlmm_ph, spec["irq_gpio"], IRQ_TYPE_LEVEL_LOW),
            f"{dev_path} must interrupt on TLMM {spec['irq_gpio']} IRQ_TYPE_LEVEL_LOW")
    require("vdd-supply" in dev and "vddl-supply" in dev, f"{dev_path} missing vdd/vddl supplies")
    if spec["wakeup"]:
        require("wakeup-source" in dev, f"{dev_path} missing wakeup-source")
    else:
        require("wakeup-source" not in dev, f"{dev_path} must not set wakeup-source")
    delay = spec.get("post_power_on_delay_ms")
    if delay is not None:
        require(u32(dev.get("post-power-on-delay-ms", b""), f"{dev_path}/post-power-on-delay-ms") == delay,
                f"{dev_path} missing post-power-on-delay-ms = {delay}")

    state_path = f"{TLMM}/{spec['pinctrl']}"
    check_pinctrl_ref(props, dev_path, state_path)
    if spec.get("subpins"):
        for sub_name, sub_pin in spec["subpins"].items():
            sub = node_at(props, f"{state_path}/{sub_name}")
            require(sub.get("pins") == sub_pin, f"unexpected pins on {state_path}/{sub_name}")
            require(sub.get("function") == b"gpio\0", f"unexpected function on {state_path}/{sub_name}")
    else:
        state = node_at(props, state_path)
        require(state.get("pins") == f"gpio{spec['irq_gpio']}\0".encode("ascii"),
                f"unexpected pins on {state_path}")
        require(state.get("function") == b"gpio\0", f"unexpected function on {state_path}")


def check_rtc_and_sdam(props: dict[str, dict[str, bytes]]) -> None:
    """Verify pmk8850_rtc configuration and safe SDAM isolation."""
    rtc = node_at(props, PMK8850_RTC)
    require(is_enabled(rtc), f"{PMK8850_RTC} is disabled")
    require(rtc.get("compatible") == b"qcom,pmk8350-rtc\0", f"unexpected compatible on {PMK8850_RTC}")
    require(u32_cells(rtc.get("reg", b""), f"{PMK8850_RTC}/reg") == (0x6100, 0x6200),
            f"unexpected reg on {PMK8850_RTC}")
    require(rtc.get("reg-names") == b"rtc\0alarm\0", f"unexpected reg-names on {PMK8850_RTC}")
    require("qcom,no-alarm" in rtc, f"{PMK8850_RTC} must preserve qcom,no-alarm")
    for forbidden in ("allow-set-time", "qcom,uefi-rtc-info", "nvmem-cells", "nvmem-cell-names"):
        require(forbidden not in rtc, f"{PMK8850_RTC} must not set {forbidden} without verified SDAM offset")

    sdam = node_at(props, PMK8850_SDAM2)
    require(sdam.get("compatible") == b"qcom,spmi-sdam\0", f"unexpected compatible on {PMK8850_SDAM2}")
    reboot_path = f"{PMK8850_SDAM2}/reboot-reason@48"
    reboot = node_at(props, reboot_path)
    require(u32_cells(reboot.get("reg", b""), f"{reboot_path}/reg") == (0x48, 0x1),
            f"unexpected reg on {reboot_path}")
    require(u32_cells(reboot.get("bits", b""), f"{reboot_path}/bits") == (1, 7),
            f"unexpected bits on {reboot_path}")


def check_gpio65_untouched(props: dict[str, dict[str, bytes]], tlmm_ph: int) -> None:
    """Verify TLMM GPIO 65 EC reset reservation is intact and unclaimed by enabled nodes."""
    tlmm = node_at(props, TLMM)
    require(tlmm.get("compatible") == b"qcom,mahua-tlmm\0", f"unexpected compatible on {TLMM}")
    ranges = u32_cells(tlmm.get("gpio-reserved-ranges", b""), f"{TLMM}/gpio-reserved-ranges")
    require(len(ranges) % 2 == 0, f"{TLMM}/gpio-reserved-ranges must have even cell count")
    pairs = [(ranges[i], ranges[i + 1]) for i in range(0, len(ranges), 2)]
    require(RESERVED_GPIO_EC_RESET in pairs, f"{TLMM} missing GPIO 65 EC reset reservation")

    g65_states = {
        u32(node["phandle"], f"{path}/phandle")
        for path, node in props.items()
        if path.startswith(f"{TLMM}/") and "phandle" in node
        and b"gpio65" in node.get("pins", b"").split(b"\0")
    }
    for path, node in props.items():
        if not is_enabled(node):
            continue
        for key, raw in node.items():
            if key == "pinctrl-0" or (key.startswith("pinctrl-") and key[8:].isdigit()):
                if len(raw) >= 4 and len(raw) % 4 == 0:
                    require(not g65_states.intersection(u32_cells(raw, f"{path}/{key}")),
                            f"enabled node {path} claims GPIO 65 via {key}")
            elif (
                key in ("gpio", "gpios", "interrupts-extended")
                or key.endswith(("-gpio", "-gpios"))
            ) and len(raw) >= 12 and len(raw) % 4 == 0:
                vals = u32_cells(raw, f"{path}/{key}")
                for idx in range(len(vals) - 1):
                    require(not (vals[idx] == tlmm_ph and vals[idx + 1] == 65),
                            f"enabled node {path} claims TLMM GPIO 65 via {key}")


def check_i2c0_5b_unbound(props: dict[str, dict[str, bytes]]) -> None:
    """Verify undocumented i2c0 @ 0x5b remains unbound in Devicetree."""
    prefix = f"{I2C0}/"
    for path, node in props.items():
        if not path.startswith(prefix):
            continue
        rel = path[len(prefix):]
        if "/" in rel:
            continue
        if rel.endswith("@5b") or (len(node.get("reg", b"")) == 4 and u32(node["reg"], f"{path}/reg") == 0x5B):
            require(False, f"{path} must remain unbound in DT until identified safely")


def audit(props: dict[str, dict[str, bytes]]) -> None:
    """Run base Mahua audit plus RTC, lid/privacy GPIO, LED, and I2C HID checks."""
    _BASE_AUDIT["audit"](props)
    tlmm = node_at(props, TLMM)
    require("gpio-controller" in tlmm and "phandle" in tlmm, f"{TLMM} missing gpio-controller/phandle")
    tlmm_ph = u32(tlmm["phandle"], f"{TLMM}/phandle")

    check_gpio65_untouched(props, tlmm_ph)
    check_gpio_keys(props, tlmm_ph)
    check_privacy_led(props, tlmm_ph)
    for spec in (
        {"bus": I2C0, "name": "touchpad@2c", "reg": 0x2c, "hid_descr": 0x20,
         "irq_gpio": 3, "wakeup": True, "pinctrl": "tpad-default-state"},
        {"bus": I2C0, "name": "keyboard@3a", "reg": 0x3a, "hid_descr": 0x1,
         "irq_gpio": 67, "wakeup": True, "pinctrl": "kybd-default-state"},
        {"bus": I2C8, "name": "touchscreen@14", "reg": 0x14, "hid_descr": 0x1,
         "irq_gpio": 51, "wakeup": False, "post_power_on_delay_ms": 200,
         "pinctrl": "ts0-default-state",
         "subpins": {"int-n-pins": b"gpio51\0", "reset-n-pins": b"gpio48\0"}},
    ):
        check_i2c_hid_device(props, tlmm_ph, spec)
    check_i2c0_5b_unbound(props)
    check_rtc_and_sdam(props)


def load_dtb_bytes(path: Path) -> bytes:
    """Load DTB bytes directly from a .dtb file or YOGA.DTB inside an SGL disk image."""
    require(path.is_file(), f"missing file: {path}")
    raw = path.read_bytes()
    if raw[:4] == b"\xd0\x0d\xfe\xed":
        return raw
    media = _BASE_AUDIT["media"]
    media["verify"](path, mahua=True)
    volume = media["v1"]["fat_reader"](raw, media["OFFSET"], int.from_bytes(raw[458:462], "little"))
    return volume("YOGA.DTB")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate compiled Mahua 83QR DTB for RTC, lid/privacy GPIO, LED, I2C HID, and GPIO 65 safety."
    )
    parser.add_argument("target", type=Path, help="Path to compiled Mahua .dtb (or SGL .img containing YOGA.DTB)")
    args = parser.parse_args(argv)
    audit(nodes(load_dtb_bytes(args.target)))
    print("83QR Mahua input/RTC DTB checked: switch-lid(92), switch-camera-privacy(99), "
          "privacy-led(111), touchpad@2c, keyboard@3a, touchscreen@14, pmk8850_rtc, GPIO 65 reserved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
