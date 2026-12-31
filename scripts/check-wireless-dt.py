#!/usr/bin/env python3
"""Validate WCN7850 wireless DT wiring (PMU, PCIe4 Wi-Fi 7, UART14 BT, PCIe6 isolation)."""
import argparse
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
audit_v12 = runpy.run_path(str(HERE / "audit-v12.py"))
nodes = audit_v12["nodes"]

WCN_PMU_LDOS = {
    "ldo0": "vreg_pmu_rfa_cmn",
    "ldo1": "vreg_pmu_aon_0p59",
    "ldo2": "vreg_pmu_wlcx_0p8",
    "ldo3": "vreg_pmu_wlmx_0p85",
    "ldo4": "vreg_pmu_btcmx_0p85",
    "ldo5": "vreg_pmu_rfa_0p8",
    "ldo6": "vreg_pmu_rfa_1p2",
    "ldo7": "vreg_pmu_rfa_1p8",
    "ldo8": "vreg_pmu_pcie_0p9",
    "ldo9": "vreg_pmu_pcie_1p8",
}

WIFI_SUPPLIES = {
    "vddaon-supply": "ldo1",
    "vddwlcx-supply": "ldo2",
    "vddwlmx-supply": "ldo3",
    "vddrfacmn-supply": "ldo0",
    "vddrfa0p8-supply": "ldo5",
    "vddrfa1p2-supply": "ldo6",
    "vddrfa1p8-supply": "ldo7",
    "vddpcie0p9-supply": "ldo8",
    "vddpcie1p8-supply": "ldo9",
}

BT_SUPPLIES = {
    "vddaon-supply": "ldo1",
    "vddwlcx-supply": "ldo2",
    "vddwlmx-supply": "ldo3",
    "vddrfacmn-supply": "ldo0",
    "vddrfa0p8-supply": "ldo5",
    "vddrfa1p2-supply": "ldo6",
    "vddrfa1p8-supply": "ldo7",
}

EXPECTED_RESERVED_GPIOS = (4, 4, 10, 2, 44, 4, 65, 1)

TLMM = "/soc@0/pinctrl@f100000"
SMMU = "/soc@0/iommu@15480000"
WCN_PMU = "/wcn7850-pmu"
WCN_3P3 = "/regulator-wcn-3p3"
WCN_0P95 = "/regulator-wcn-0p95"
WWAN_REG = "/regulator-wwan"
VREG_L15B_E0 = "/soc@0/rsc@18900000/regulators-0/ldo15"
VREG_L1C_E1 = "/soc@0/rsc@18900000/regulators-1/ldo1"
VREG_L4F_E1 = "/soc@0/rsc@18900000/regulators-3/ldo4"
PCIE4 = "/soc@0/pcie@1bf0000"
PCIE4_PHY = "/soc@0/phy@1bf6000"
PCIE4_PORT0 = f"{PCIE4}/pcie@0"
WIFI_NODE = f"{PCIE4_PORT0}/wifi@0"
PCIE6 = "/soc@0/pcie@1c00000"
PCIE6_PHY = "/soc@0/phy@1c06000"
PCIE6_PORT0 = f"{PCIE6}/pcie@0"
UART14 = "/soc@0/geniqup@ac0000/serial@a98000"
BT_NODE = f"{UART14}/bluetooth"


def require(ok, why):
    if not ok:
        raise ValueError(why)


def _u32(raw, ctx):
    require(len(raw) == 4, f"Expected 32-bit cell for {ctx}, got {len(raw)} bytes")
    return struct.unpack(">I", raw)[0]


def _u32s(raw, count, ctx):
    require(len(raw) == count * 4, f"Expected {count} cells for {ctx}, got {len(raw)} bytes")
    return struct.unpack(f">{count}I", raw)


def _cstr(raw, ctx):
    require(raw.endswith(b"\0"), f"Unterminated string for {ctx}")
    return raw[:-1].decode("ascii")


def _cstrs(raw, ctx):
    require(raw.endswith(b"\0"), f"Unterminated string list for {ctx}")
    return [s.decode("ascii") for s in raw[:-1].split(b"\0")]


def _node(props, path):
    require(path in props, f"Missing DT node {path}")
    return props[path]


def _phandle(props, path):
    node = _node(props, path)
    require("phandle" in node and len(node["phandle"]) == 4, f"Missing phandle on {path}")
    return node["phandle"]


def _status(node):
    return _cstr(node.get("status", b"okay\0"), "status")


def _is_enabled(node):
    return _status(node) in ("okay", "ok")


def _is_disabled(node):
    return _status(node) == "disabled"


def _check_voltage(node, expected_uv, ctx):
    lo = _u32(node.get("regulator-min-microvolt", b""), f"{ctx}.regulator-min-microvolt")
    hi = _u32(node.get("regulator-max-microvolt", b""), f"{ctx}.regulator-max-microvolt")
    require(lo <= hi <= 5500000, f"Out-of-spec voltage range [{lo}, {hi}] uV on {ctx}")
    if expected_uv is not None:
        require(lo == expected_uv and hi == expected_uv,
                f"Expected {expected_uv} uV on {ctx}, got [{lo}, {hi}]")


def _check_gpio(node, prop_name, tlmm_ph, pin, flags, reserved, ctx):
    require(prop_name in node, f"Missing {prop_name} on {ctx}")
    ph, num, fl = _u32s(node[prop_name], 3, f"{ctx}.{prop_name}")
    require(ph == _u32(tlmm_ph, "tlmm phandle"), f"{ctx}.{prop_name} does not reference TLMM")
    require(num == pin and fl == flags,
            f"Expected GPIO ({pin}, {flags}) on {ctx}.{prop_name}, got ({num}, {fl})")
    require(num not in reserved, f"GPIO {num} on {ctx}.{prop_name} hits reserved TLMM range")
    return num


def _pinctrl_pins(props, state_path):
    _node(props, state_path)
    pins = set()
    prefix = state_path + "/"
    for path, node in ([ (state_path, props[state_path]) ] +
                       [(p, n) for p, n in props.items() if p.startswith(prefix)]):
        if "pins" in node:
            for name in _cstrs(node["pins"], f"{path}.pins"):
                require(name.startswith("gpio") and name[4:].isdigit(),
                        f"Unexpected pin name {name!r} at {path}")
                pins.add(int(name[4:]))
    require(pins, f"No GPIO pins found under pinctrl state {state_path}")
    return pins


def _check_pinctrl(props, node, state_path, expected_pins, reserved, ctx):
    state_ph = _phandle(props, state_path)
    require(node.get("pinctrl-0") == state_ph,
            f"{ctx}.pinctrl-0 does not reference {state_path}")
    pins = _pinctrl_pins(props, state_path)
    require(pins == expected_pins,
            f"Expected pins {sorted(expected_pins)} at {state_path}, got {sorted(pins)}")
    require(pins.isdisjoint(reserved),
            f"Pinctrl {state_path} uses reserved TLMM GPIOs: {sorted(pins & reserved)}")
    return pins


def _parse_reg_pairs(node, ctx):
    raw = node.get("reg", b"")
    require(raw and len(raw) % 16 == 0, f"Invalid 64-bit reg property on {ctx}")
    cells = struct.unpack(f">{len(raw) // 4}I", raw)
    return [((cells[i] << 32) | cells[i + 1], (cells[i + 2] << 32) | cells[i + 3])
            for i in range(0, len(cells), 4)]


def _parse_pci_ranges(node, ctx):
    raw = node.get("ranges", b"")
    require(raw and len(raw) % 28 == 0, f"Invalid PCI ranges property on {ctx}")
    cells = struct.unpack(f">{len(raw) // 4}I", raw)
    return [((cells[i + 3] << 32) | cells[i + 4], (cells[i + 5] << 32) | cells[i + 6])
            for i in range(0, len(cells), 7)]


def _parse_map(node, prop_name, expected_target_ph, ctx):
    raw = node.get(prop_name, b"")
    require(len(raw) == 16, f"Expected 4-cell {prop_name} on {ctx}, got {len(raw)} bytes")
    _, target_ph, base, length = struct.unpack(">4I", raw)
    require(target_ph == _u32(expected_target_ph, f"{ctx}.{prop_name} target"),
            f"{ctx}.{prop_name} points to unexpected phandle {target_ph:#x}")
    require(length > 0, f"Zero-length {prop_name} on {ctx}")
    return (base, length)


def _overlaps(spans_a, spans_b):
    for a0, alen in spans_a:
        a1 = a0 + alen
        for b0, blen in spans_b:
            b1 = b0 + blen
            if a0 < b1 and b0 < a1:
                return (a0, alen), (b0, blen)
    return None


def _check_wcn7850_pmu(props, tlmm_ph, reserved):
    reg_3p3 = _node(props, WCN_3P3)
    require(_cstr(reg_3p3.get("compatible", b""), WCN_3P3) == "regulator-fixed",
            f"{WCN_3P3} must be regulator-fixed")
    require(_cstr(reg_3p3.get("regulator-name", b""), WCN_3P3) == "VREG_WCN_3P3",
            f"Unexpected regulator-name on {WCN_3P3}")
    _check_voltage(reg_3p3, 3300000, WCN_3P3)
    require("enable-active-high" in reg_3p3, f"{WCN_3P3} missing enable-active-high")
    _check_gpio(reg_3p3, "gpio", tlmm_ph, 94, 0, reserved, WCN_3P3)
    pins = set()
    pins |= _check_pinctrl(props, reg_3p3, f"{TLMM}/wcn-sw-en-state", {94}, reserved, WCN_3P3)

    reg_0p95 = _node(props, WCN_0P95)
    require(_cstr(reg_0p95.get("compatible", b""), WCN_0P95) == "regulator-fixed",
            f"{WCN_0P95} must be regulator-fixed")
    require(_cstr(reg_0p95.get("regulator-name", b""), WCN_0P95) == "VREG_WCN_0P95",
            f"Unexpected regulator-name on {WCN_0P95}")
    _check_voltage(reg_0p95, 950000, WCN_0P95)
    require(reg_0p95.get("vin-supply") == _phandle(props, WCN_3P3),
            f"{WCN_0P95}.vin-supply must reference {WCN_3P3}")

    l15b = _node(props, VREG_L15B_E0)
    require(_cstr(l15b.get("regulator-name", b""), VREG_L15B_E0) == "vreg_l15b_e0",
            f"Unexpected regulator-name on {VREG_L15B_E0}")
    _check_voltage(l15b, 1800000, VREG_L15B_E0)
    l15b_ph = _phandle(props, VREG_L15B_E0)

    pmu = _node(props, WCN_PMU)
    require(_cstr(pmu.get("compatible", b""), WCN_PMU) == "qcom,wcn7850-pmu",
            f"Unexpected compatible on {WCN_PMU}")
    require(_is_enabled(pmu), f"{WCN_PMU} must be enabled")
    require(pmu.get("vdd-supply") == _phandle(props, WCN_0P95),
            f"{WCN_PMU}.vdd-supply must reference {WCN_0P95}")
    for rail in ("vddio-supply", "vddaon-supply", "vdddig-supply",
                 "vddrfa1p2-supply", "vddrfa1p8-supply"):
        require(pmu.get(rail) == l15b_ph, f"{WCN_PMU}.{rail} must reference {VREG_L15B_E0}")

    _check_gpio(pmu, "wlan-enable-gpios", tlmm_ph, 117, 0, reserved, WCN_PMU)
    _check_gpio(pmu, "bt-enable-gpios", tlmm_ph, 116, 0, reserved, WCN_PMU)
    pins |= _check_pinctrl(props, pmu, f"{TLMM}/wcn-wlan-bt-en-state", {116, 117}, reserved, WCN_PMU)
    pins |= {94, 116, 117}

    ldos = {}
    seen_ph = set()
    for ldo_name, reg_name in WCN_PMU_LDOS.items():
        path = f"{WCN_PMU}/regulators/{ldo_name}"
        ldo = _node(props, path)
        require(_cstr(ldo.get("regulator-name", b""), path) == reg_name,
                f"Expected regulator-name {reg_name!r} on {path}")
        if "regulator-min-microvolt" in ldo or "regulator-max-microvolt" in ldo:
            _check_voltage(ldo, None, path)
        ph = _phandle(props, path)
        require(ph not in seen_ph, f"Duplicate LDO phandle on {path}")
        seen_ph.add(ph)
        ldos[ldo_name] = ph
    return ldos, pins


def _check_ldo_supplies(node, expected_map, ldos, ctx):
    for prop_name, ldo_name in expected_map.items():
        require(prop_name in node, f"Missing {prop_name} on {ctx}")
        require(node[prop_name] == ldos[ldo_name],
                f"{ctx}.{prop_name} must reference {WCN_PMU}/regulators/{ldo_name}")
    extra = {k for k in node if k.endswith("-supply")} - set(expected_map)
    require(not extra, f"Unexpected supplies on {ctx}: {sorted(extra)}")


def _check_pcie4_wifi(props, ldos, tlmm_ph, smmu_ph, reserved):
    host = _node(props, PCIE4)
    require(_is_enabled(host), f"{PCIE4} must be enabled")
    require(_u32(host.get("linux,pci-domain", b""), f"{PCIE4}.linux,pci-domain") == 4,
            f"{PCIE4} must have linux,pci-domain = <4>")
    _parse_map(host, "iommu-map", smmu_ph, PCIE4)
    pins = _check_pinctrl(props, host, f"{TLMM}/pcie4-default-state",
                          {146, 147, 148}, reserved, PCIE4)

    phy = _node(props, PCIE4_PHY)
    require(_is_enabled(phy), f"{PCIE4_PHY} must be enabled")
    _check_voltage(_node(props, VREG_L1C_E1), 912000, VREG_L1C_E1)
    _check_voltage(_node(props, VREG_L4F_E1), 1200000, VREG_L4F_E1)
    require(phy.get("vdda-phy-supply") == _phandle(props, VREG_L1C_E1),
            f"{PCIE4_PHY}.vdda-phy-supply must reference {VREG_L1C_E1}")
    require(phy.get("vdda-pll-supply") == _phandle(props, VREG_L4F_E1),
            f"{PCIE4_PHY}.vdda-pll-supply must reference {VREG_L4F_E1}")

    port = _node(props, PCIE4_PORT0)
    require(_is_enabled(port), f"{PCIE4_PORT0} must be enabled")
    require(port.get("phys") == _phandle(props, PCIE4_PHY),
            f"{PCIE4_PORT0}.phys must reference {PCIE4_PHY}")
    _check_gpio(port, "reset-gpios", tlmm_ph, 146, 1, reserved, PCIE4_PORT0)
    _check_gpio(port, "wake-gpios", tlmm_ph, 148, 1, reserved, PCIE4_PORT0)

    wifi = _node(props, WIFI_NODE)
    require(_is_enabled(wifi), f"{WIFI_NODE} must be enabled")
    compat = _cstrs(wifi.get("compatible", b""), f"{WIFI_NODE}.compatible")
    require(compat and compat[0] == "pci17cb,1107",
            f"Expected compatible 'pci17cb,1107' on {WIFI_NODE}, got {compat}")
    reg = _u32s(wifi.get("reg", b""), 5, f"{WIFI_NODE}.reg")
    require(reg == (0x10000, 0, 0, 0, 0), f"Unexpected PCI reg {reg} on {WIFI_NODE}")
    _check_ldo_supplies(wifi, WIFI_SUPPLIES, ldos, WIFI_NODE)
    return pins


def _check_uart14_bt(props, ldos, reserved):
    aliases = _node(props, "/aliases")
    require(_cstr(aliases.get("serial1", b""), "/aliases.serial1") == UART14,
            f"/aliases/serial1 must point to {UART14}")

    uart = _node(props, UART14)
    require(_is_enabled(uart), f"{UART14} must be enabled")
    u_compat = _cstrs(uart.get("compatible", b""), f"{UART14}.compatible")
    require("qcom,geni-uart" in u_compat, f"Unexpected compatible on {UART14}: {u_compat}")
    pins = _check_pinctrl(props, uart, f"{TLMM}/qup-uart14-default-state",
                          {56, 57, 58, 59}, reserved, UART14)

    bt = _node(props, BT_NODE)
    require(_is_enabled(bt), f"{BT_NODE} must be enabled")
    b_compat = _cstrs(bt.get("compatible", b""), f"{BT_NODE}.compatible")
    require("qcom,wcn7850-bt" in b_compat, f"Unexpected compatible on {BT_NODE}: {b_compat}")
    speed = _u32(bt.get("max-speed", b""), f"{BT_NODE}.max-speed")
    require(speed == 3200000, f"Expected max-speed = 3200000 on {BT_NODE}, got {speed}")
    _check_ldo_supplies(bt, BT_SUPPLIES, ldos, BT_NODE)
    return pins


def _check_pcie6_wwan(props, ldos, tlmm_ph, smmu_ph, reserved, wireless_pins,
                      require_pcie6_disabled):
    pcie4 = _node(props, PCIE4)
    pcie6 = _node(props, PCIE6)
    phy6 = _node(props, PCIE6_PHY)
    port6 = _node(props, PCIE6_PORT0)

    if require_pcie6_disabled:
        require(_is_disabled(pcie6) and _is_disabled(phy6),
                f"{PCIE6} and {PCIE6_PHY} must be disabled")
    else:
        require(_is_enabled(pcie6) == _is_enabled(phy6),
                f"{PCIE6} and {PCIE6_PHY} have inconsistent status "
                f"({_status(pcie6)} vs {_status(phy6)})")

    require(_u32(pcie6.get("linux,pci-domain", b""), f"{PCIE6}.linux,pci-domain") == 6,
            f"{PCIE6} must have linux,pci-domain = <6>")
    require(_u32(pcie6["linux,pci-domain"], PCIE6) != _u32(pcie4["linux,pci-domain"], PCIE4),
            f"{PCIE6} and {PCIE4} share linux,pci-domain")

    # Verify non-overlapping IOMMU stream IDs, MSI maps, MMIO regs, and PCI windows.
    gic_ph = struct.pack(">I", _u32s(pcie4.get("msi-map", b""), 4, f"{PCIE4}.msi-map")[1])
    iommu4 = _parse_map(pcie4, "iommu-map", smmu_ph, PCIE4)
    iommu6 = _parse_map(pcie6, "iommu-map", smmu_ph, PCIE6)
    require(not _overlaps([iommu4], [iommu6]),
            f"{PCIE6} iommu-map {iommu6} overlaps {PCIE4} {iommu4}")
    msi4 = _parse_map(pcie4, "msi-map", gic_ph, PCIE4)
    msi6 = _parse_map(pcie6, "msi-map", gic_ph, PCIE6)
    require(not _overlaps([msi4], [msi6]),
            f"{PCIE6} msi-map {msi6} overlaps {PCIE4} {msi4}")

    reg4, reg6 = _parse_reg_pairs(pcie4, PCIE4), _parse_reg_pairs(pcie6, PCIE6)
    require(not _overlaps(reg4, reg6), f"{PCIE6} reg overlaps {PCIE4} reg")
    rng4, rng6 = _parse_pci_ranges(pcie4, PCIE4), _parse_pci_ranges(pcie6, PCIE6)
    require(not _overlaps(rng4, rng6), f"{PCIE6} ranges overlap {PCIE4} ranges")

    # Verify PCIe6 does not claim WCN7850 children, PHY, or power rails.
    require(port6.get("phys") == _phandle(props, PCIE6_PHY),
            f"{PCIE6_PORT0}.phys must reference {PCIE6_PHY}")
    wcn_phandles = set(ldos.values()) | {
        _phandle(props, WCN_0P95), _phandle(props, WCN_3P3), _phandle(props, VREG_L15B_E0)
    }
    for path, node in props.items():
        if path == PCIE6 or path.startswith(PCIE6 + "/") or path in (PCIE6_PHY, WWAN_REG):
            if path.startswith(PCIE6 + "/"):
                require(not path.endswith("/wifi@0"),
                        f"Unexpected wifi@0 child under {PCIE6}: {path}")
                if "compatible" in node:
                    compat = _cstrs(node["compatible"], path)
                    require(not any("wcn7850" in c or c == "pci17cb,1107" for c in compat),
                            f"WCN7850 compatible {compat} under {path}")
            for key, val in node.items():
                if key.endswith("-supply"):
                    require(val not in wcn_phandles,
                            f"{path}.{key} shares WCN7850/PMU supply rail")

    wwan_pins = set()
    if WWAN_REG in props:
        wwan = props[WWAN_REG]
        _check_voltage(wwan, 3300000, WWAN_REG)
        require(pcie6.get("vddpe-3v3-supply") == _phandle(props, WWAN_REG),
                f"{PCIE6}.vddpe-3v3-supply must reference {WWAN_REG}")
        wwan_pins.add(_check_gpio(wwan, "gpio", tlmm_ph, 246, 0, reserved, WWAN_REG))
        wwan_pins |= _check_pinctrl(props, wwan, f"{TLMM}/wwan-reg-en-state",
                                    {246}, reserved, WWAN_REG)

    _check_gpio(port6, "reset-gpios", tlmm_ph, 149, 1, reserved, PCIE6_PORT0)
    _check_gpio(port6, "wake-gpios", tlmm_ph, 151, 1, reserved, PCIE6_PORT0)
    wwan_pins |= _check_pinctrl(props, pcie6, f"{TLMM}/pcie6-default-state",
                                {149, 150, 151}, reserved, PCIE6)
    require(wwan_pins.isdisjoint(wireless_pins),
            f"PCIe6 WWAN GPIOs {sorted(wwan_pins & wireless_pins)} conflict with WCN7850")
    return _status(pcie6)


def audit(props, *, require_pcie6_disabled=False):
    """Validate all WCN7850 Wi-Fi 7, Bluetooth, and PCIe6 WWAN isolation rules."""
    tlmm = _node(props, TLMM)
    tlmm_ph = _phandle(props, TLMM)
    smmu_ph = _phandle(props, SMMU)
    res_raw = tlmm.get("gpio-reserved-ranges", b"")
    require(_u32s(res_raw, 8, f"{TLMM}.gpio-reserved-ranges") == EXPECTED_RESERVED_GPIOS,
            "TLMM gpio-reserved-ranges (including EC reset GPIO 65) altered")
    reserved = {
        pin
        for base, count in zip(EXPECTED_RESERVED_GPIOS[0::2], EXPECTED_RESERVED_GPIOS[1::2])
        for pin in range(base, base + count)
    }

    ldos, pmu_pins = _check_wcn7850_pmu(props, tlmm_ph, reserved)
    pcie4_pins = _check_pcie4_wifi(props, ldos, tlmm_ph, smmu_ph, reserved)
    uart_pins = _check_uart14_bt(props, ldos, reserved)
    require(pmu_pins.isdisjoint(pcie4_pins) and pmu_pins.isdisjoint(uart_pins)
            and pcie4_pins.isdisjoint(uart_pins),
            "GPIO overlap among WCN7850 PMU, PCIe4, and UART14")
    pcie6_status = _check_pcie6_wwan(
        props, ldos, tlmm_ph, smmu_ph, reserved,
        pmu_pins | pcie4_pins | uart_pins, require_pcie6_disabled,
    )
    return {
        "pmu_ldos": len(ldos),
        "wifi_supplies": len(WIFI_SUPPLIES),
        "bt_supplies": len(BT_SUPPLIES),
        "pcie6_status": pcie6_status,
    }


def _find_tool(name):
    for candidate in (Path.home() / "sgl-swarm/tools/root/usr/bin" / name,
                      Path.home() / "sgl-swarm/tools/root/bin" / name):
        if candidate.is_file():
            return str(candidate)
    found = shutil.which(name)
    require(found is not None, f"Missing required DT tool: {name}")
    return found


def _tool_env():
    env = os.environ.copy()
    tools_root = Path.home() / "sgl-swarm/tools/root"
    if tools_root.is_dir():
        env["PATH"] = f"{tools_root}/usr/bin:{tools_root}/bin:{env.get('PATH', '')}"
        ld = env.get("LD_LIBRARY_PATH", "")
        extra = f"{tools_root}/usr/lib/x86_64-linux-gnu:{tools_root}/usr/lib"
        env["LD_LIBRARY_PATH"] = f"{extra}:{ld}" if ld else extra
    return env


def _compile_dts(dts_text, ref_dir, out_dtb, *, overlay=False):
    qcom = ref_dir / "arch/arm64/boot/dts/qcom"
    inc = ref_dir / "include"
    require(qcom.is_dir() and inc.is_dir(), f"Missing kernel DTS headers under {ref_dir}")
    env = _tool_env()
    cpp = _find_tool("cpp-13" if shutil.which("cpp-13", path=env["PATH"]) else "gcc")
    dtc = _find_tool("dtc")
    src = out_dtb.with_suffix(".dts" if not overlay else ".dtso")
    pp = out_dtb.with_suffix(".pp")
    src.write_text(dts_text, encoding="utf-8")
    subprocess.run(
        [cpp, "-nostdinc", "-I", str(ROOT / "hardware"), "-I", str(qcom), "-I", str(inc),
         "-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(src), "-o", str(pp)],
        env=env, check=True, capture_output=True, text=True,
    )
    cmd = [dtc, "-q", "-I", "dts", "-O", "dtb", "-@", "-i", str(qcom), "-i", str(ROOT / "hardware")]
    if not overlay:
        cmd += ["-b", "0"]
    cmd += ["-o", str(out_dtb), str(pp)]
    subprocess.run(cmd, env=env, check=True, capture_output=True, text=True)
    return out_dtb


def _load_target(target, overlays, ref_dir):
    if target is None:
        target = ROOT / "hardware/glymur-lenovo-yoga-slim7x.dts"
    require(target.is_file(), f"Target does not exist: {target}")
    raw = target.read_bytes()
    if raw[:4] == b"\xd0\x0d\xfe\xed" or target.suffix == ".dtb":
        if not overlays:
            return raw
        with tempfile.TemporaryDirectory(prefix="sgl-wdt-") as td:
            tdir = Path(td)
            return _apply_overlays(target, overlays, ref_dir, tdir).read_bytes()
    if target.suffix == ".img":
        media = runpy.run_path(str(HERE / "pack-v11.py"))
        lba = int.from_bytes(raw[458:462], "little")
        dtb_bytes = media["v1"]["fat_reader"](raw, media["OFFSET"], lba)("YOGA.DTB")
        if not overlays:
            return dtb_bytes
        with tempfile.TemporaryDirectory(prefix="sgl-wdt-") as td:
            tdir = Path(td)
            base = tdir / "base.dtb"
            base.write_bytes(dtb_bytes)
            return _apply_overlays(base, overlays, ref_dir, tdir).read_bytes()

    dts_text = raw.decode("utf-8")
    if target.resolve() == (ROOT / "hardware/glymur-lenovo-yoga-slim7x.dts").resolve():
        dts_text = runpy.run_path(str(HERE / "mahua.py"))["adapt"](dts_text)
    with tempfile.TemporaryDirectory(prefix="sgl-wdt-") as td:
        tdir = Path(td)
        base = _compile_dts(dts_text, ref_dir, tdir / "base.dtb")
        if overlays:
            base = _apply_overlays(base, overlays, ref_dir, tdir)
        return base.read_bytes()


def _apply_overlays(base_dtb, overlays, ref_dir, tdir):
    env = _tool_env()
    fdtoverlay = _find_tool("fdtoverlay")
    dtbos = []
    for idx, ov in enumerate(overlays):
        require(ov.is_file(), f"Overlay does not exist: {ov}")
        if ov.suffix == ".dtbo" or ov.read_bytes()[:4] == b"\xd0\x0d\xfe\xed":
            dtbos.append(ov)
        else:
            dtbos.append(_compile_dts(ov.read_text(encoding="utf-8"), ref_dir,
                                      tdir / f"ov-{idx}.dtbo", overlay=True))
    merged = tdir / "merged.dtb"
    subprocess.run([fdtoverlay, "-i", str(base_dtb), "-o", str(merged), *map(str, dtbos)],
                   env=env, check=True, capture_output=True, text=True)
    return merged


def audit_dtb(path, *, require_pcie6_disabled=False):
    """Parse a compiled .dtb file and validate its wireless device-tree wiring."""
    return audit(nodes(Path(path).read_bytes()),
                 require_pcie6_disabled=require_pcie6_disabled)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("target", nargs="?", type=Path,
                    help="DTB, raw disk .img, or .dts (default: Mahua-adapted Yoga 83QR DTS)")
    ap.add_argument("--overlay", action="append", default=[], type=Path,
                    help="Optional .dtso or .dtbo overlay to apply before auditing")
    ap.add_argument("--linux-ref", type=Path,
                    default=Path.home() / "sgl-swarm/upstream-ref/v7.4",
                    help="Linux source tree for DTS/DTSO preprocessing")
    ap.add_argument("--require-pcie6-disabled", action="store_true",
                    help="Require PCIe6 WWAN and its PHY to be disabled")
    args = ap.parse_args(argv)
    try:
        dtb_bytes = _load_target(args.target, args.overlay, args.linux_ref)
        summary = audit(nodes(dtb_bytes), require_pcie6_disabled=args.require_pcie6_disabled)
    except (ValueError, subprocess.CalledProcessError, OSError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(f"PASS wireless DT check: {summary['pmu_ldos']} PMU LDOs, "
          f"{summary['wifi_supplies']} Wi-Fi supplies, {summary['bt_supplies']} BT supplies, "
          f"pcie6={summary['pcie6_status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
