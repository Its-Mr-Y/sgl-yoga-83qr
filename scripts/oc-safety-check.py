#!/usr/bin/env python3
"""Audit experimental performance/overclock DTBs, DTBOs, and DTS/DTSO overlays.

Verifies the five mandatory Lenovo Yoga Slim 7x Gen 11 (83QR X2E-80-100 Mahua)
hardware safety invariants before any experimental profile is tested or packaged:
  (a) NO critical thermal trip > 115000 mC (and CPU/GPU critical trips intact);
  (b) NO regulator voltage exceeds the original board max-microvolt;
  (c) GPIO 65 EC reset remains reserved in TLMM gpio-reserved-ranges;
  (d) GPU OPPs >= 572 MHz preserve qcom,opp-acd-level droop mitigation (and GMU QMP);
  (e) 12-core Mahua topology intact (2x6 cluster0/cluster1, no cluster2 phantoms).
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile

MAX_CRITICAL_TEMP_MC = 115_000
EC_RESET_GPIO = 65
REQUIRED_GPIO_RESERVATIONS = ((4, 4), (10, 2), (44, 4), (65, 1))
BOARD_COMPATIBLE = b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0"

# Authentic Qualcomm Glymur/Mahua GPU OPPs >= 572 MHz and their ACD droop codes
# from upstream arch/arm64/boot/dts/qcom/glymur.dtsi (gpu_opp_table).
MIN_GPU_ACD_HZ = 572_000_000
EXPECTED_GPU_ACD_LEVELS = {
    572_000_000: 0xE02D5FFD,
    760_000_000: 0xC0285FFD,
    820_000_000: 0xA82E5FFD,
    915_000_000: 0x882D5FFD,
    1_070_000_000: 0x882B5FFD,
    1_185_000_000: 0x882A5FFD,
    1_350_000_000: 0x882A5FFD,
    1_550_000_000: 0xA8295FFD,
    1_700_000_000: 0x88295FFD,
    1_850_000_000: 0x88285FFD,
}
UNACCEL_GPU_OPPS_HZ = {310_000_000, 410_000_000}

EXPECTED_MAHUA_CPUS = {
    f"cpu@{(cluster << 16) | (core << 8):x}": (cluster << 16) | (core << 8)
    for cluster in range(2)
    for core in range(6)
}

FORBIDDEN_CLUSTER2_LABELS = {
    "bwmon_cluster2",
    "cluster2_pd",
    "cpu_map_cluster2",
    "cti_wpss",
    "pcie3_phy",
    "pcie3a",
    "pmcx0102_d_e0",
    "pmcx0102_d0_thermal",
    "pmh0104_i_e0",
    "pmh0104_i0_thermal",
    "pmh0104_j_e0",
    "pmh0104_j0_thermal",
    "thermal_aoss_6",
    "thermal_aoss_7",
    "thermal_cpuillc_2_1",
    "thermal_cpullc_2_0",
    "thermal_ddr_2",
    "thermal_gpu_3_0",
    "thermal_gpu_3_1",
    "thermal_gpu_3_2",
    "thermal_qmx_2_0",
    "thermal_qmx_2_1",
    "thermal_qmx_2_2",
    "thermal_qmx_2_3",
    "thermal_qmx_2_4",
    "thermal_video_1",
    "tsens6",
    "tsens7",
}
FORBIDDEN_CLUSTER2_LABELS.update(f"cpu{i}" for i in range(12, 18))
FORBIDDEN_CLUSTER2_LABELS.update(f"cpu_pd{i}" for i in range(12, 18))
FORBIDDEN_CLUSTER2_LABELS.update(
    f"thermal_cpu_2_{c}_{s}" for c in range(6) for s in range(2)
)

FORBIDDEN_CLUSTER2_PMICS = {"pmic@3", "pmic@8", "pmic@9"}
FORBIDDEN_CLUSTER2_TSENS = {"thermal-sensor@c232000", "thermal-sensor@c233000"}

# Baseline regulator-max-microvolt limits (uV) for Lenovo Yoga Slim 7x Gen 11
# from hardware/glymur-lenovo-yoga-slim7x.dts (v7.4) and upstream master
# glymur-cob.dtsi + glymur-lenovo-yoga-slim7x.dts.
BASELINE_REGULATOR_MAX_UV = {
    # Fixed board regulators
    "VREG_EDP_3P3": 3_300_000,
    "regulator-edp-3p3": 3_300_000,
    "vreg_edp_3p3": 3_300_000,
    "VREG_MISC_3P3": 3_300_000,
    "regulator-misc-3p3": 3_300_000,
    "vreg_misc_3p3": 3_300_000,
    "VREG_NVME_3P3": 3_300_000,
    "regulator-nvme": 3_300_000,
    "vreg_nvme": 3_300_000,
    "VREG_WCN_0P95": 950_000,
    "regulator-wcn-0p95": 950_000,
    "vreg_wcn_0p95": 950_000,
    "VREG_WCN_3P3": 3_300_000,
    "regulator-wcn-3p3": 3_300_000,
    "vreg_wcn_3p3": 3_300_000,
    "VREG_WWAN_3P3": 3_300_000,
    "regulator-wwan": 3_300_000,
    "vreg_wwan": 3_300_000,
    # v7.4 RPMh regulators
    "vreg_l1b_e0": 1_800_000,
    "vreg_l7b_e0": 3_072_000,
    "vreg_l8b_e0": 3_304_000,
    "vreg_l9b_e0": 2_960_000,
    "vreg_l10b_e0": 1_800_000,
    "vreg_l11b_e0": 1_200_000,
    "vreg_l12b_e0": 1_200_000,
    "vreg_l15b_e0": 1_800_000,
    "vreg_l17b_e0": 2_504_000,
    "vreg_l18b_e0": 1_200_000,
    "vreg_l1c_e1": 912_000,
    "vreg_l2c_e1": 1_200_000,
    "vreg_l3c_e1": 936_000,
    "vreg_l4c_e1": 912_000,
    "vreg_s7f_e0": 1_200_000,
    "vreg_s8f_e0": 952_000,
    "vreg_l2f_e0": 936_000,
    "vreg_l3f_e0": 912_000,
    "vreg_l1f_e1": 904_000,
    "vreg_l2f_e1": 880_000,
    "vreg_l4f_e1": 1_200_000,
    "vreg_l1h_e0": 936_000,
    "vreg_l2h_e0": 880_000,
    "vreg_l3h_e0": 1_800_000,
    "vreg_l4h_e0": 1_200_000,
    # master RPMh regulators
    "vreg_l1b0": 1_800_000,
    "vreg_l7b0": 3_072_000,
    "vreg_l8b0": 3_304_000,
    "vreg_l10b0": 1_800_000,
    "vreg_l11b0": 1_200_000,
    "vreg_l12b0": 1_200_000,
    "vreg_l15b0": 1_800_000,
    "vreg_l17b0": 2_504_000,
    "vreg_l18b0": 1_200_000,
    "vreg_l1c1": 912_000,
    "vreg_l2c1": 1_216_000,
    "vreg_l3c1": 952_000,
    "vreg_l4c1": 912_000,
    "vreg_l2f0": 944_000,
    "vreg_l3f0": 912_000,
    "vreg_s7f0": 1_200_000,
    "vreg_s8f0": 952_000,
    "vreg_s9f0": 1_904_000,
    "vreg_l1f1": 904_000,
    "vreg_l2f1": 880_000,
    "vreg_l4f1": 1_200_000,
    "vreg_l1h0": 936_000,
    "vreg_l2h0": 880_000,
    "vreg_l3h0": 1_800_000,
    "vreg_l4h0": 1_200_000,
}

BOARD_MAX_REGULATOR_CEILING_UV = max(BASELINE_REGULATOR_MAX_UV.values())


def u32_be(raw: bytes | None) -> int | None:
    if raw is None or len(raw) != 4:
        return None
    return struct.unpack(">I", raw)[0]


def s32_be(raw: bytes | None) -> int | None:
    if raw is None or len(raw) != 4:
        return None
    return struct.unpack(">i", raw)[0]


def u64_be(raw: bytes | None) -> int | None:
    if raw is None or len(raw) != 8:
        return None
    return struct.unpack(">Q", raw)[0]


def u32_list(raw: bytes | None) -> list[int] | None:
    if raw is None or len(raw) % 4 != 0:
        return None
    count = len(raw) // 4
    return list(struct.unpack(f">{count}I", raw))


def cstr(raw: bytes | None) -> str:
    if not raw:
        return ""
    return raw.split(b"\0", 1)[0].decode("ascii", errors="replace")


def cstr_list(raw: bytes | None) -> list[str]:
    if not raw:
        return []
    parts = [p.decode("ascii", errors="replace") for p in raw.split(b"\0")]
    return [p for p in parts if p]


def parse_fdt(data: bytes) -> dict[str, dict[str, bytes]]:
    """Parse a Flattened Device Tree (.dtb or .dtbo) without external libfdt."""
    if len(data) < 40:
        raise ValueError("FDT truncated (< 40 bytes)")
    magic, size, pos, strings, _, _, _, _, slen, nlen = struct.unpack_from(">10I", data)
    end = pos + nlen
    if magic != 0xD00DFEED or size != len(data) or end > size or strings + slen > size:
        raise ValueError("invalid FDT header or bounds")
    stack: list[str] = []
    props: dict[str, dict[str, bytes]] = {}
    while pos + 4 <= end:
        (token,) = struct.unpack_from(">I", data, pos)
        pos += 4
        if token == 1:  # FDT_BEGIN_NODE
            stop = data.index(b"\0", pos, end)
            stack.append(data[pos:stop].decode("ascii"))
            path = "/".join(stack) or "/"
            if path in props:
                raise ValueError(f"duplicate FDT node: {path}")
            props[path] = {}
            pos = (stop + 4) & ~3
        elif token == 2:  # FDT_END_NODE
            if not stack:
                raise ValueError("unbalanced FDT end-node token")
            stack.pop()
        elif token == 3:  # FDT_PROP
            if pos + 8 > end:
                raise ValueError("truncated FDT property header")
            length, offset = struct.unpack_from(">II", data, pos)
            pos += 8
            if not stack or pos + length > end or offset >= slen:
                raise ValueError("invalid FDT property bounds")
            key_end = data.index(b"\0", strings + offset, strings + slen)
            key = data[strings + offset:key_end].decode("ascii")
            path = "/".join(stack) or "/"
            if key in props[path]:
                raise ValueError(f"duplicate FDT property {key} on {path}")
            props[path][key] = data[pos:pos + length]
            pos = (pos + length + 3) & ~3
        elif token == 9:  # FDT_END
            if stack:
                raise ValueError("unterminated FDT nodes")
            return props
        elif token != 4:  # FDT_NOP
            raise ValueError(f"unknown FDT token {token}")
    raise ValueError("missing FDT_END token")


def is_overlay_fdt(props: dict[str, dict[str, bytes]]) -> bool:
    """Return True when the parsed FDT is a device tree overlay (.dtbo)."""
    return any(
        k == "/__fixups__" or (k.startswith("/fragment@") and f"{k}/__overlay__" in props)
        for k in props
    )


def parse_fixups(props: dict[str, dict[str, bytes]]) -> dict[str, list[tuple[str, str, int]]]:
    """Map external phandle label -> list of (node_path, prop_name, byte_offset)."""
    out: dict[str, list[tuple[str, str, int]]] = {}
    fixups = props.get("/__fixups__", {})
    for label, raw in fixups.items():
        entries: list[tuple[str, str, int]] = []
        for item in cstr_list(raw):
            parts = item.split(":", 2)
            if len(parts) == 3:
                try:
                    entries.append((parts[0], parts[1], int(parts[2])))
                except ValueError:
                    pass
        out[label] = entries
    return out


def parse_dts_regulators(board_dts: Path) -> dict[str, int]:
    """Extract label/node/regulator-name -> max-microvolt from a board DTS."""
    if not board_dts.is_file():
        return {}
    text = board_dts.read_text(encoding="utf-8", errors="replace")
    # Strip C comments before scanning braces
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)

    limits: dict[str, int] = {}
    stack: list[tuple[str, str]] = []
    block_props: list[dict[str, str]] = []

    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        m_open = re.match(r"^(?:([A-Za-z_][A-Za-z0-9_]*)\s*:\s*)?([A-Za-z0-9_,.-]+(?:@[A-Za-z0-9_,.-]+)?)\s*\{\s*$", s)
        if m_open:
            label = m_open.group(1) or ""
            node = m_open.group(2)
            stack.append((label, node))
            block_props.append({})
            continue
        if s.startswith("};"):
            if stack:
                label, node = stack.pop()
                props = block_props.pop()
                if "max_uv" in props:
                    uv = int(props["max_uv"], 0)
                    for key in (label, node, props.get("name", "")):
                        if key:
                            limits[key] = uv
            continue
        if block_props:
            m_uv = re.match(r"^regulator-max-microvolt\s*=\s*<\s*([0-9]+|0x[0-9a-fA-F]+)\s*>\s*;", s)
            if m_uv:
                block_props[-1]["max_uv"] = m_uv.group(1)
            m_nm = re.match(r'^regulator-name\s*=\s*"([^"]+)"\s*;', s)
            if m_nm:
                block_props[-1]["name"] = m_nm.group(1)
    return limits


def load_board_regulator_limits(
    base_props: dict[str, dict[str, bytes]] | None = None,
    board_dts: Path | None = None,
) -> tuple[dict[str, int], dict[str, int]]:
    """Build (by_path, by_name) max-microvolt baseline tables."""
    by_name = dict(BASELINE_REGULATOR_MAX_UV)
    if board_dts is not None:
        by_name.update(parse_dts_regulators(board_dts))

    by_path: dict[str, int] = {}
    if base_props is not None:
        # When an authoritative base DTB is supplied, reset by_name to base DTB + canonical map
        # and record exact path limits from the base DTB.
        for path, node in base_props.items():
            max_uv = u32_be(node.get("regulator-max-microvolt"))
            if max_uv is not None:
                by_path[path] = max_uv
                reg_name = cstr(node.get("regulator-name"))
                if reg_name:
                    by_name[reg_name] = max_uv
                base_node_name = path.rsplit("/", 1)[-1]
                if base_node_name.startswith("regulator-"):
                    by_name[base_node_name] = max_uv
    return by_path, by_name


def _ranges_cover_gpio(ranges: list[int], gpio: int) -> bool:
    for i in range(0, len(ranges), 2):
        start, count = ranges[i], ranges[i + 1]
        if start <= gpio < start + count:
            return True
    return False


def _check_gpio_reserved_ranges(raw: bytes | None, context: str, errs: list[str]) -> list[tuple[int, int]]:
    vals = u32_list(raw)
    if vals is None or len(vals) < 2 or len(vals) % 2 != 0:
        errs.append(f"{context}: invalid or missing gpio-reserved-ranges")
        return []
    pairs = [(vals[i], vals[i + 1]) for i in range(0, len(vals), 2)]
    if not _ranges_cover_gpio(vals, EC_RESET_GPIO):
        errs.append(
            f"{context}: GPIO {EC_RESET_GPIO} (EC reset) is NOT reserved in gpio-reserved-ranges {pairs}"
        )
    for req_start, req_count in REQUIRED_GPIO_RESERVATIONS:
        for pin in range(req_start, req_start + req_count):
            if not _ranges_cover_gpio(vals, pin):
                errs.append(
                    f"{context}: required reserved GPIO {pin} (from <{req_start} {req_count}>) missing from {pairs}"
                )
                break
    return pairs


def _check_shared_addresses(props: dict[str, dict[str, bytes]], errs: list[str]) -> int:
    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for path, node in props.items():
        parent, _, child = path.rpartition("/")
        if "@" in child and "reg" in node:
            groups[parent, child.split("@")[-1]].append(path)
    pairs = 0
    for group in groups.values():
        if len(group) < 2:
            continue
        enabled = [n for n in group if props[n].get("status", b"okay\0") in (b"okay\0", b"ok\0")]
        if len(enabled) > 1:
            errs.append(f"multiple enabled siblings at shared address: {enabled}")
        pairs += len(group) * (len(group) - 1) // 2
    return pairs


def audit_full_dtb(
    props: dict[str, dict[str, bytes]],
    baseline_by_path: dict[str, int],
    baseline_by_name: dict[str, int],
    strict_baseline_paths: bool = False,
) -> tuple[list[str], dict]:
    """Audit a complete (base or overlay-merged) Mahua DTB against all 5 safety invariants."""
    errs: list[str] = []
    details: dict[str, object] = {}

    # (e) 12-core Mahua topology intact
    root_compat = props.get("/", {}).get("compatible", b"")
    if root_compat != BOARD_COMPATIBLE:
        errs.append(f"unexpected root compatible {root_compat!r}; expected {BOARD_COMPATIBLE!r}")

    cpus = {
        name.rsplit("/", 1)[-1]: node
        for name, node in props.items()
        if name.startswith("/cpus/cpu@") and name.count("/") == 2
    }
    if set(cpus.keys()) != set(EXPECTED_MAHUA_CPUS.keys()):
        errs.append(
            f"12-core Mahua CPU topology violated: found {len(cpus)} CPUs ({sorted(cpus.keys())[:6]}...)"
        )
    for name, expected_mpidr in EXPECTED_MAHUA_CPUS.items():
        node = cpus.get(name)
        if node is None:
            continue
        reg_val = u64_be(node.get("reg"))
        if reg_val != expected_mpidr:
            errs.append(f"/cpus/{name} reg={reg_val} != expected MPIDR {expected_mpidr:#x}")

    cpu_map_clusters = {
        p.rsplit("/", 1)[-1]
        for p in props
        if p.startswith("/cpus/cpu-map/") and p.count("/") == 3
    }
    if cpu_map_clusters != {"cluster0", "cluster1"}:
        errs.append(f"cpu-map clusters must be {{cluster0, cluster1}}, got {sorted(cpu_map_clusters)}")

    for cluster in range(2):
        cores = {
            p.rsplit("/", 1)[-1]
            for p in props
            if p.startswith(f"/cpus/cpu-map/cluster{cluster}/") and p.count("/") == 4
        }
        expected_cores = {f"core{i}" for i in range(6)}
        if cores != expected_cores:
            errs.append(f"cpu-map/cluster{cluster} cores {sorted(cores)} != {sorted(expected_cores)}")
            continue
        for core in range(6):
            mpidr = (cluster << 16) | (core << 8)
            cpu_name = f"cpu@{mpidr:x}"
            cpu_node = cpus.get(cpu_name, {})
            ref_node = props.get(f"/cpus/cpu-map/cluster{cluster}/core{core}", {})
            if not cpu_node.get("phandle") or cpu_node.get("phandle") != ref_node.get("cpu"):
                errs.append(f"cpu-map/cluster{cluster}/core{core} phandle mismatch for /cpus/{cpu_name}")

    spmi0 = "/soc@0/arbiter@c400000/spmi@c426000"
    for bad_pmic in sorted(FORBIDDEN_CLUSTER2_PMICS):
        if f"{spmi0}/{bad_pmic}" in props:
            errs.append(f"phantom cluster-2 PMIC present: {spmi0}/{bad_pmic}")

    for bad_tsens in sorted(FORBIDDEN_CLUSTER2_TSENS):
        ts_path = f"/soc@0/{bad_tsens}"
        if ts_path in props:
            errs.append(f"phantom cluster-2/Glymur-only TSENS present: {ts_path}")

    for bad_tz in sorted(p for p in props if p.startswith("/thermal-zones/cpu-2-") or p.startswith("/thermal-zones/gpu-3-")):
        if bad_tz.count("/") == 2:
            errs.append(f"phantom cluster-2/Glymur-only thermal zone present: {bad_tz}")

    shared_pairs = _check_shared_addresses(props, errs)
    details["cpus"] = len(cpus)
    details["shared_address_pairs"] = shared_pairs

    # (a) NO critical thermal trip > 115000 mC
    critical_trips = 0
    zones_with_critical: set[str] = set()
    for path, node in props.items():
        if not path.startswith("/thermal-zones/") or "/trips/" not in path:
            continue
        trip_type = cstr(node.get("type"))
        node_name = path.rsplit("/", 1)[-1]
        is_crit = trip_type == "critical" or (not trip_type and node_name.endswith(("critical", "-crit")))
        temp_mc = s32_be(node.get("temperature"))
        if is_crit:
            critical_trips += 1
            zone_path = "/".join(path.split("/")[:3])
            if temp_mc is None:
                errs.append(f"critical trip {path} missing valid 32-bit temperature")
                continue
            if temp_mc <= 0:
                errs.append(f"invalid critical trip temperature {temp_mc} mC at {path}")
            elif temp_mc > MAX_CRITICAL_TEMP_MC:
                errs.append(
                    f"critical trip {path} temperature {temp_mc} mC exceeds {MAX_CRITICAL_TEMP_MC} mC limit"
                )
            else:
                zones_with_critical.add(zone_path)
        elif temp_mc is not None and temp_mc > MAX_CRITICAL_TEMP_MC:
            errs.append(
                f"thermal trip {path} ({trip_type or 'unknown'}) temperature {temp_mc} mC exceeds {MAX_CRITICAL_TEMP_MC} mC ceiling"
            )

    if critical_trips == 0:
        errs.append("no critical thermal trips found under /thermal-zones")

    for zpath in sorted(p for p in props if p.startswith("/thermal-zones/") and p.count("/") == 2):
        if zpath not in zones_with_critical:
            errs.append(f"thermal zone {zpath} is missing an active critical trip <= {MAX_CRITICAL_TEMP_MC} mC")
    details["critical_trips_checked"] = critical_trips

    # (b) NO regulator voltage exceeds original board max-microvolt
    regulators_checked = 0
    for path, node in props.items():
        has_max = "regulator-max-microvolt" in node
        has_min = "regulator-min-microvolt" in node
        if not (has_max or has_min):
            continue
        regulators_checked += 1
        max_uv = u32_be(node.get("regulator-max-microvolt")) if has_max else None
        min_uv = u32_be(node.get("regulator-min-microvolt")) if has_min else None
        if has_max and max_uv is None:
            errs.append(f"{path}: invalid regulator-max-microvolt property")
            continue
        if has_min and min_uv is None:
            errs.append(f"{path}: invalid regulator-min-microvolt property")
            continue
        if max_uv is not None and min_uv is not None and min_uv > max_uv:
            errs.append(f"{path}: inverted regulator voltage range {min_uv} > {max_uv} uV")

        reg_name = cstr(node.get("regulator-name"))
        base_name = path.rsplit("/", 1)[-1]
        limit: int | None = None
        if path in baseline_by_path:
            limit = baseline_by_path[path]
        elif reg_name in baseline_by_name:
            limit = baseline_by_name[reg_name]
        elif base_node_match := baseline_by_name.get(base_name):
            limit = base_node_match

        if limit is not None:
            if max_uv is not None and max_uv > limit:
                errs.append(
                    f"{path} ({reg_name or base_name}): regulator-max-microvolt {max_uv} uV exceeds original board max {limit} uV"
                )
            if min_uv is not None and min_uv > limit:
                errs.append(
                    f"{path} ({reg_name or base_name}): regulator-min-microvolt {min_uv} uV exceeds original board max {limit} uV"
                )
        else:
            if strict_baseline_paths and baseline_by_path:
                errs.append(
                    f"{path} ({reg_name or base_name}): regulator voltage property not present in baseline board DTB"
                )
            elif max_uv is not None and max_uv > BOARD_MAX_REGULATOR_CEILING_UV:
                errs.append(
                    f"{path} ({reg_name or base_name}): regulator-max-microvolt {max_uv} uV exceeds board ceiling {BOARD_MAX_REGULATOR_CEILING_UV} uV"
                )
    details["regulators_checked"] = regulators_checked

    # (c) GPIO 65 EC reset remains reserved
    tlmm_path = "/soc@0/pinctrl@f100000" if "/soc@0/pinctrl@f100000" in props else None
    if tlmm_path is None:
        for path, node in props.items():
            if path.startswith("/soc@0/pinctrl@") and any(
                "tlmm" in c and "lpass" not in c for c in cstr_list(node.get("compatible"))
            ):
                tlmm_path = path
                break
    if tlmm_path is None:
        errs.append("TLMM pinctrl node missing")
    else:
        pairs = _check_gpio_reserved_ranges(
            props[tlmm_path].get("gpio-reserved-ranges"), tlmm_path, errs
        )
        details["gpio_reserved_ranges"] = pairs
        tlmm_phandle = u32_be(props[tlmm_path].get("phandle"))
        active_pinctrls: set[int] = set()
        for path, node in props.items():
            if node.get("status", b"okay\0") not in (b"okay\0", b"ok\0"):
                continue
            for k, v in node.items():
                if k.startswith("pinctrl-") and k[8:].isdigit():
                    ph_list = u32_list(v)
                    if ph_list:
                        active_pinctrls.update(ph_list)

        for path, node in props.items():
            if path.startswith(tlmm_path + "/") and "pins" in node:
                if "gpio65" in cstr_list(node.get("pins")):
                    ph = u32_be(node.get("phandle"))
                    parent_ph = u32_be(props.get(path.rpartition("/")[0], {}).get("phandle"))
                    if (ph is not None and ph in active_pinctrls) or (
                        parent_ph is not None and parent_ph in active_pinctrls
                    ):
                        errs.append(f"{path}: active pinctrl state claims reserved EC reset gpio65")

        if tlmm_phandle is not None:
            gpio_cells_by_phandle: dict[int, int] = {}
            for node in props.values():
                if "gpio-controller" in node:
                    ph = u32_be(node.get("phandle"))
                    gc = u32_be(node.get("#gpio-cells"))
                    if ph is not None and gc is not None:
                        gpio_cells_by_phandle[ph] = gc
            for path, node in props.items():
                if node.get("status", b"okay\0") not in (b"okay\0", b"ok\0"):
                    continue
                for k, v in node.items():
                    if k == "gpios" or k.endswith("-gpios"):
                        cells = u32_list(v)
                        if not cells:
                            continue
                        idx = 0
                        while idx < len(cells):
                            ph = cells[idx]
                            nc = gpio_cells_by_phandle.get(ph, 2)
                            if idx + nc >= len(cells):
                                break
                            if ph == tlmm_phandle and nc >= 1 and cells[idx + 1] == EC_RESET_GPIO:
                                errs.append(f"{path} ({k}): references reserved EC reset TLMM GPIO {EC_RESET_GPIO}")
                            idx += 1 + nc

    # (d) GPU OPPs preserve qcom,opp-acd-level droop mitigation (and GMU QMP)
    gpu_path = None
    for path, node in props.items():
        if path == "/soc@0/gpu@3d00000" or (
            path.startswith("/soc@0/gpu@") and any("qcom,adreno" in c for c in cstr_list(node.get("compatible")))
        ):
            gpu_path = path
            break
    if gpu_path is None:
        errs.append("Adreno GPU node missing")
    else:
        opp_table_path = f"{gpu_path}/opp-table"
        opp_ph = u32_be(props[gpu_path].get("operating-points-v2"))
        if opp_ph is not None:
            for path, node in props.items():
                if u32_be(node.get("phandle")) == opp_ph:
                    opp_table_path = path
                    break
        if opp_table_path not in props:
            errs.append(f"GPU OPP table missing at {opp_table_path}")
        else:
            opp_nodes = [
                (p, n)
                for p, n in sorted(props.items())
                if p.startswith(opp_table_path + "/") and p.count("/") == opp_table_path.count("/") + 1
            ]
            if not opp_nodes:
                errs.append(f"GPU OPP table {opp_table_path} has no OPP entries")
            acd_verified = 0
            for opp_path, opp_node in opp_nodes:
                hz = u64_be(opp_node.get("opp-hz"))
                if hz is None:
                    errs.append(f"{opp_path}: missing or invalid opp-hz")
                    continue
                if hz >= MIN_GPU_ACD_HZ:
                    acd = u32_be(opp_node.get("qcom,opp-acd-level"))
                    if acd is None or acd == 0:
                        errs.append(f"{opp_path} ({hz // 1_000_000} MHz): missing or zero qcom,opp-acd-level")
                        continue
                    expected_acd = EXPECTED_GPU_ACD_LEVELS.get(hz)
                    if expected_acd is not None and acd != expected_acd:
                        errs.append(
                            f"{opp_path} ({hz // 1_000_000} MHz): qcom,opp-acd-level {acd:#010x} != authentic {expected_acd:#010x}"
                        )
                    acd_verified += 1
            details["gpu_acd_opps_verified"] = acd_verified

    gmu_path = None
    for path, node in props.items():
        if path.startswith("/soc@0/gmu@") and any("qcom,adreno-gmu" in c for c in cstr_list(node.get("compatible"))):
            gmu_path = path
            break
    if gmu_path is None:
        errs.append("Adreno GMU node missing")
    elif "qcom,qmp" not in props[gmu_path]:
        errs.append(f"{gmu_path}: missing qcom,qmp property required for GPU ACD probe")

    return errs, details


def _fragment_target(frag_path: str, props: dict[str, dict[str, bytes]], rev_fixups: dict[str, str]) -> str:
    if frag_path in rev_fixups:
        return f"&{rev_fixups[frag_path]}"
    tpath = cstr(props.get(frag_path, {}).get("target-path"))
    return tpath or frag_path


def _parse_opp_hz(opp_path: str, opp_node: dict[str, bytes]) -> int | None:
    hz = u64_be(opp_node.get("opp-hz"))
    if hz is not None:
        return hz
    m = re.match(r"^opp-([0-9]+)$", opp_path.rsplit("/", 1)[-1])
    return int(m.group(1)) if m else None


def audit_overlay_dtbo(
    props: dict[str, dict[str, bytes]],
    baseline_by_name: dict[str, int],
) -> tuple[list[str], dict]:
    """Audit a standalone compiled .dtbo overlay against the 5 safety invariants."""
    errs: list[str] = []
    fixups = parse_fixups(props)
    rev_fixups: dict[str, str] = {}
    for label, entries in fixups.items():
        for node_path, prop_name, offset in entries:
            if prop_name == "target" and offset == 0:
                rev_fixups[node_path] = label

    # (e) Check forbidden cluster-2 / Glymur-only symbols or nodes
    for label in sorted(fixups):
        if label in FORBIDDEN_CLUSTER2_LABELS:
            errs.append(f"overlay references forbidden Glymur/cluster-2 label &{label}")
    for path in sorted(props):
        if path == "/__fixups__" or path == "/__local_fixups__" or path == "/__symbols__":
            continue
        parts = path.split("/")
        if any(p in FORBIDDEN_CLUSTER2_PMICS or p in FORBIDDEN_CLUSTER2_TSENS for p in parts):
            errs.append(f"overlay touches forbidden Glymur/cluster-2 node: {path}")
        if any(re.match(r"^cpu@2[0-9a-f]+$", p) or p == "cluster2" for p in parts):
            errs.append(f"overlay touches forbidden cluster-2 CPU topology node: {path}")
        if any(p.startswith(("cpu-2-", "gpu-3-")) for p in parts):
            errs.append(f"overlay touches forbidden cluster-2/Glymur thermal zone: {path}")

    fragments = sorted(p for p in props if p.startswith("/fragment@") and p.count("/") == 1)
    gpu_acd_checked = 0
    regulators_checked = 0
    critical_checked = 0

    for frag in fragments:
        target = _fragment_target(frag, props, rev_fixups)
        ov_root = f"{frag}/__overlay__"
        ov_nodes = {p: n for p, n in props.items() if p == ov_root or p.startswith(ov_root + "/")}

        # If fragment targets /cpus or /cpus/cpu-map directly, ensure no cluster2 / core removal
        if target in ("&cpus", "&cpu_map", "/cpus", "/cpus/cpu-map"):
            for p in ov_nodes:
                bname = p.rsplit("/", 1)[-1]
                if bname.startswith("cpu@") and bname not in EXPECTED_MAHUA_CPUS:
                    errs.append(f"overlay {target} introduces non-Mahua CPU node {bname}")
                if bname == "cluster2":
                    errs.append(f"overlay {target} introduces forbidden cluster2")

        # (a) Thermal trips inside overlay
        for p, n in ov_nodes.items():
            bname = p.rsplit("/", 1)[-1]
            trip_type = cstr(n.get("type"))
            is_crit = (
                trip_type == "critical"
                or bname.endswith(("critical", "-crit"))
                or (p == ov_root and "critical" in target)
            )
            if "critical" in target and trip_type and trip_type != "critical":
                errs.append(f"overlay {target} ({p}) changes critical trip type to {trip_type!r}")
            temp_mc = s32_be(n.get("temperature"))
            if temp_mc is not None:
                if is_crit:
                    critical_checked += 1
                    if temp_mc <= 0 or temp_mc > MAX_CRITICAL_TEMP_MC:
                        errs.append(
                            f"overlay {target} ({p}) critical trip {temp_mc} mC violates 1..{MAX_CRITICAL_TEMP_MC} mC"
                        )
                elif "/trips/" in p or bname.startswith("trip"):
                    if temp_mc > MAX_CRITICAL_TEMP_MC:
                        errs.append(
                            f"overlay {target} ({p}) trip {temp_mc} mC exceeds {MAX_CRITICAL_TEMP_MC} mC ceiling"
                        )

        # (b) Regulator microvolts inside overlay
        for p, n in ov_nodes.items():
            has_max = "regulator-max-microvolt" in n
            has_min = "regulator-min-microvolt" in n
            if not (has_max or has_min):
                continue
            regulators_checked += 1
            max_uv = u32_be(n.get("regulator-max-microvolt")) if has_max else None
            min_uv = u32_be(n.get("regulator-min-microvolt")) if has_min else None
            if has_max and max_uv is None:
                errs.append(f"overlay {target} ({p}): invalid regulator-max-microvolt")
                continue
            if has_min and min_uv is None:
                errs.append(f"overlay {target} ({p}): invalid regulator-min-microvolt")
                continue
            if max_uv is not None and min_uv is not None and min_uv > max_uv:
                errs.append(f"overlay {target} ({p}): inverted voltage {min_uv} > {max_uv} uV")

            candidates = []
            reg_name = cstr(n.get("regulator-name"))
            if reg_name:
                candidates.append(reg_name)
            if p == ov_root and target.startswith("&"):
                candidates.append(target[1:])
            candidates.append(p.rsplit("/", 1)[-1])
            limit = next((baseline_by_name[c] for c in candidates if c in baseline_by_name), None)
            if limit is not None:
                if max_uv is not None and max_uv > limit:
                    errs.append(
                        f"overlay {target} ({p}): regulator-max-microvolt {max_uv} uV exceeds board max {limit} uV"
                    )
                if min_uv is not None and min_uv > limit:
                    errs.append(
                        f"overlay {target} ({p}): regulator-min-microvolt {min_uv} uV exceeds board max {limit} uV"
                    )
            elif max_uv is not None and max_uv > BOARD_MAX_REGULATOR_CEILING_UV:
                errs.append(
                    f"overlay {target} ({p}): regulator-max-microvolt {max_uv} uV exceeds board ceiling {BOARD_MAX_REGULATOR_CEILING_UV} uV"
                )

        # (c) GPIO 65 EC reset in TLMM fragments
        if target in ("&tlmm", "/soc@0/pinctrl@f100000") or target.startswith("/soc@0/pinctrl@"):
            ov_props = ov_nodes.get(ov_root, {})
            if "gpio-reserved-ranges" in ov_props:
                _check_shared = _check_gpio_reserved_ranges(
                    ov_props["gpio-reserved-ranges"], f"overlay {target}", errs
                )
                del _check_shared
            for p, n in ov_nodes.items():
                if "pins" in n and "gpio65" in cstr_list(n.get("pins")):
                    errs.append(f"overlay {target} ({p}) claims reserved EC reset gpio65")

        # (d) GPU OPPs preserve qcom,opp-acd-level
        opp_roots: list[str] = []
        if (
            target == "&gpu_opp_table"
            or target.endswith("/opp-table")
            or b"operating-points-v2-adreno\0" in ov_nodes.get(ov_root, {}).get("compatible", b"")
        ):
            opp_roots.append(ov_root)
        elif target in ("&gpu", "/soc@0/gpu@3d00000") and f"{ov_root}/opp-table" in ov_nodes:
            opp_roots.append(f"{ov_root}/opp-table")

        for opp_root in opp_roots:
            for p, n in ov_nodes.items():
                if p == opp_root or not p.startswith(opp_root + "/"):
                    continue
                if p.count("/") != opp_root.count("/") + 1:
                    continue
                hz = _parse_opp_hz(p, n)
                if hz is None or hz < MIN_GPU_ACD_HZ:
                    continue
                gpu_acd_checked += 1
                is_new_opp = (
                    hz not in EXPECTED_GPU_ACD_LEVELS
                    and hz not in UNACCEL_GPU_OPPS_HZ
                ) or ("opp-hz" in n)
                if "qcom,opp-acd-level" in n:
                    acd = u32_be(n.get("qcom,opp-acd-level"))
                    if acd is None or acd == 0:
                        errs.append(f"overlay {target} ({p}): invalid or zero qcom,opp-acd-level")
                        continue
                    expected_acd = EXPECTED_GPU_ACD_LEVELS.get(hz)
                    if expected_acd is not None and acd != expected_acd:
                        errs.append(
                            f"overlay {target} ({p}): qcom,opp-acd-level {acd:#010x} != authentic {expected_acd:#010x}"
                        )
                elif is_new_opp:
                    errs.append(
                        f"overlay {target} ({p}): GPU OPP >= 572 MHz defines/adds OPP without qcom,opp-acd-level"
                    )

        if target in ("&gmu", "/soc@0/gmu@3d6c000", "/soc@0/gmu@3d6a000"):
            status = cstr(ov_nodes.get(ov_root, {}).get("status"))
            if status == "disabled":
                errs.append(f"overlay {target}: disables GMU (breaks GPU ACD droop mitigation)")

    return errs, {
        "fragments": len(fragments),
        "critical_trips_checked": critical_checked,
        "regulators_checked": regulators_checked,
        "gpu_acd_opps_checked": gpu_acd_checked,
    }


def _find_repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _tool_env() -> dict[str, str]:
    env = os.environ.copy()
    tools_root = Path.home() / "sgl-swarm" / "tools" / "root"
    if tools_root.is_dir():
        env["PATH"] = f"{tools_root}/usr/bin:{tools_root}/bin:{env.get('PATH', '')}"
        ld = env.get("LD_LIBRARY_PATH", "")
        extra_ld = f"{tools_root}/usr/lib/x86_64-linux-gnu:{tools_root}/usr/lib"
        env["LD_LIBRARY_PATH"] = f"{extra_ld}:{ld}" if ld else extra_ld
    return env


def _which(tool: str, env: dict[str, str]) -> str | None:
    return shutil.which(tool, path=env.get("PATH"))


def _choose_ref(dts_text: str, requested_ref: str) -> str:
    if requested_ref in ("v7.4", "master"):
        return requested_ref
    if "glymur-cob.dtsi" in dts_text or "vreg_l15b0" in dts_text or "rpmh_vregs_" in dts_text:
        return "master"
    return "v7.4"


def _compile_dts(
    dts_path: Path,
    out_path: Path,
    upstream_ref: Path,
    ref: str,
    repo_root: Path,
    env: dict[str, str],
    is_overlay: bool,
) -> tuple[bool, str]:
    cpp = _which("cpp-13", env) or _which("cpp", env)
    dtc = _which("dtc", env)
    if not cpp or not dtc:
        return False, "cpp-13/dtc not found in PATH or ~/sgl-swarm/tools/root"
    qcom = upstream_ref / ref / "arch/arm64/boot/dts/qcom"
    inc = upstream_ref / ref / "include"
    if not qcom.is_dir():
        return False, f"upstream-ref DTS directory missing: {qcom}"

    pp = out_path.with_suffix(".pp")
    cpp_cmd = [
        cpp, "-nostdinc",
        "-I", str(dts_path.parent),
        "-I", str(repo_root / "hardware"),
        "-I", str(qcom),
        "-I", str(inc),
        "-undef", "-D__DTS__", "-x", "assembler-with-cpp",
        str(dts_path), "-o", str(pp),
    ]
    r1 = subprocess.run(cpp_cmd, env=env, capture_output=True, text=True)
    if r1.returncode != 0:
        return False, f"cpp failed ({ref}): {r1.stderr[-800:]}"

    dtc_cmd = [dtc, "-I", "dts", "-O", "dtb", "-@", "-i", str(qcom), "-i", str(dts_path.parent)]
    if not is_overlay:
        dtc_cmd += ["-b", "0"]
    dtc_cmd += ["-o", str(out_path), str(pp)]
    r2 = subprocess.run(dtc_cmd, env=env, capture_output=True, text=True)
    if r2.returncode != 0:
        return False, f"dtc failed ({ref}): {r2.stderr[-800:]}"
    return True, f"compiled ({ref})"


def _build_base_mahua_dtb(
    tmp_dir: Path,
    upstream_ref: Path,
    ref: str,
    repo_root: Path,
    env: dict[str, str],
) -> Path | None:
    if ref == "v7.4":
        board_dts = repo_root / "hardware/glymur-lenovo-yoga-slim7x.dts"
        mahua_py = repo_root / "scripts/mahua.py"
        if not (board_dts.is_file() and mahua_py.is_file()):
            return None
        mod = runpy.run_path(str(mahua_py))
        adapted = mod["adapt"](board_dts.read_text(encoding="utf-8"))
    else:
        board_dts = upstream_ref / "master/arch/arm64/boot/dts/qcom/glymur-lenovo-yoga-slim7x.dts"
        if not board_dts.is_file():
            return None
        adapted = (
            board_dts.read_text(encoding="utf-8")
            .replace('#include "glymur-cob.dtsi"', '#include "mahua.dtsi"')
            .replace(
                'compatible = "lenovo,yoga-slim7x-gen11", "qcom,glymur";',
                'compatible = "lenovo,yoga-slim7x-gen11", "qcom,mahua";',
            )
        )

    src = tmp_dir / f"base-{ref}-mahua.dts"
    out = tmp_dir / f"base-{ref}-mahua.dtb"
    src.write_text(adapted, encoding="utf-8")
    ok, _ = _compile_dts(src, out, upstream_ref, ref, repo_root, env, is_overlay=False)
    return out if ok else None


def audit_file(
    target: Path,
    base_dtb: Path | None = None,
    ref: str = "auto",
    upstream_ref: Path | None = None,
    no_merge: bool = False,
) -> dict:
    """Audit a single .dtb, .dtbo, .dts, or .dtso file and return a structured report."""
    repo_root = _find_repo_root()
    board_dts = repo_root / "hardware/glymur-lenovo-yoga-slim7x.dts"
    env = _tool_env()

    if upstream_ref is None:
        env_ref = os.environ.get("SGL_UPSTREAM_REF")
        if env_ref:
            upstream_ref = Path(env_ref)
        elif (repo_root.parent.parent / "upstream-ref").is_dir():
            upstream_ref = repo_root.parent.parent / "upstream-ref"
        else:
            upstream_ref = Path.home() / "sgl-swarm" / "upstream-ref"

    base_props = parse_fdt(base_dtb.read_bytes()) if base_dtb is not None else None
    baseline_by_path, baseline_by_name = load_board_regulator_limits(
        base_props=base_props,
        board_dts=board_dts if board_dts.is_file() else None,
    )

    errs: list[str] = []
    notes: list[str] = []
    checks: dict[str, object] = {}

    if not target.is_file():
        return {"file": str(target), "ok": False, "errors": [f"file not found: {target}"], "notes": [], "checks": {}}

    suffix = target.suffix.lower()
    with tempfile.TemporaryDirectory(prefix="sgl_oc_audit_") as td:
        tdir = Path(td)
        dtb_or_dtbo: Path | None = None
        selected_ref = ref if ref in ("v7.4", "master") else "v7.4"

        if suffix in (".dts", ".dtso"):
            txt = target.read_text(encoding="utf-8", errors="replace")
            is_overlay = suffix == ".dtso" or "/plugin/;" in txt
            selected_ref = _choose_ref(txt, ref)
            compiled = tdir / (target.stem + (".dtbo" if is_overlay else ".dtb"))
            ok, msg = _compile_dts(target, compiled, upstream_ref, selected_ref, repo_root, env, is_overlay=is_overlay)
            if not ok and ref == "auto":
                other_ref = "master" if selected_ref == "v7.4" else "v7.4"
                ok2, msg2 = _compile_dts(target, compiled, upstream_ref, other_ref, repo_root, env, is_overlay=is_overlay)
                if ok2:
                    ok, msg, selected_ref = ok2, msg2, other_ref
            if not ok:
                return {
                    "file": str(target),
                    "ok": False,
                    "errors": [f"DT compilation failed: {msg}"],
                    "notes": notes,
                    "checks": checks,
                }
            notes.append(msg)
            dtb_or_dtbo = compiled
        elif suffix in (".dtb", ".dtbo"):
            dtb_or_dtbo = target
        else:
            return {
                "file": str(target),
                "ok": False,
                "errors": [f"unsupported file extension {suffix!r} (expected .dtb, .dtbo, .dts, .dtso)"],
                "notes": notes,
                "checks": checks,
            }

        props = parse_fdt(dtb_or_dtbo.read_bytes())
        if is_overlay_fdt(props):
            ov_errs, ov_details = audit_overlay_dtbo(props, baseline_by_name)
            errs.extend(ov_errs)
            checks["overlay"] = ov_details

            if not no_merge:
                fdtoverlay = _which("fdtoverlay", env)
                effective_base = base_dtb
                if effective_base is None and upstream_ref.is_dir():
                    effective_base = _build_base_mahua_dtb(tdir, upstream_ref, selected_ref, repo_root, env)
                    if effective_base is not None:
                        notes.append(f"auto-built {selected_ref} Mahua base DTB")
                        base_props_auto = parse_fdt(effective_base.read_bytes())
                        baseline_by_path, baseline_by_name = load_board_regulator_limits(
                            base_props=base_props_auto,
                            board_dts=board_dts if board_dts.is_file() else None,
                        )
                if effective_base is not None and fdtoverlay:
                    merged = tdir / f"merged-{target.stem}.dtb"
                    ov = subprocess.run(
                        [fdtoverlay, "-i", str(effective_base), "-o", str(merged), str(dtb_or_dtbo)],
                        env=env, capture_output=True, text=True,
                    )
                    if ov.returncode != 0:
                        errs.append(f"fdtoverlay failed: {ov.stderr.strip()[-800:]}")
                    else:
                        merged_props = parse_fdt(merged.read_bytes())
                        m_errs, m_details = audit_full_dtb(
                            merged_props, baseline_by_path, baseline_by_name,
                            strict_baseline_paths=(base_dtb is not None),
                        )
                        errs.extend(m_errs)
                        checks["merged_dtb"] = m_details
                else:
                    notes.append("merged DTB audit skipped (no --base DTB or fdtoverlay/upstream-ref)")
        else:
            f_errs, f_details = audit_full_dtb(
                props, baseline_by_path, baseline_by_name,
                strict_baseline_paths=(base_dtb is not None),
            )
            errs.extend(f_errs)
            checks["dtb"] = f_details

    return {
        "file": str(target),
        "ok": len(errs) == 0,
        "errors": errs,
        "notes": notes,
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Audit experimental 83QR Mahua OC/perf DTBs, DTBOs, DTS, and DTSO overlays."
    )
    ap.add_argument("targets", nargs="+", type=Path, help="Path(s) to .dtb, .dtbo, .dts, or .dtso files")
    ap.add_argument("--base", "--baseline", dest="base", type=Path, default=None,
                    help="Optional baseline Mahua .dtb for regulator baseline and fdtoverlay merge")
    ap.add_argument("--ref", choices=("auto", "v7.4", "master"), default="auto",
                    help="Upstream Linux DT include tree for .dts/.dtso compilation (default: auto)")
    ap.add_argument("--upstream-ref", type=Path, default=None,
                    help="Path to upstream-ref directory containing v7.4/ and master/")
    ap.add_argument("--no-merge", action="store_true",
                    help="Audit .dtbo/.dtso standalone without merging onto base Mahua DTB")
    ap.add_argument("--json", action="store_true", help="Emit JSON output")
    args = ap.parse_args(argv)

    results = []
    for target in args.targets:
        try:
            res = audit_file(
                target,
                base_dtb=args.base,
                ref=args.ref,
                upstream_ref=args.upstream_ref,
                no_merge=args.no_merge,
            )
        except Exception as exc:
            res = {"file": str(target), "ok": False, "errors": [str(exc)], "notes": [], "checks": {}}
        results.append(res)

    all_ok = all(r["ok"] for r in results)
    if args.json:
        print(json.dumps({"ok": all_ok, "results": results}, indent=2))
    else:
        for r in results:
            status = "PASS" if r["ok"] else "FAIL"
            notes = f" ({'; '.join(r['notes'])})" if r["notes"] else ""
            print(f"[{status}] {r['file']}{notes}")
            for err in r["errors"]:
                print(f"  ERROR: {err}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
