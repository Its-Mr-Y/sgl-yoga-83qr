#!/usr/bin/env python3
"""Audit a compiled Mahua DTB for CPU BWMON topology and OPP floor/ceiling invariants."""

import argparse
from pathlib import Path
import runpy
import struct
import sys
import json

a12 = runpy.run_path(str(Path(__file__).with_name("audit-v12.py")))
parse_fdt = a12["nodes"]
require = a12["require"]

BWMON_CLUSTER0_PATH = "/soc@0/pmu@100c400"
BWMON_CLUSTER1_PATH = "/soc@0/pmu@100d400"
BWMON_CLUSTER2_PATH = "/soc@0/pmu@100e400"
DEFAULT_OPP_TABLE_PATH = "/soc@0/pmu@100c400/opp-table"

EXPECTED_BOARD_COMPAT = "qcom,mahua"
EXPECTED_BWMON_COMPAT = "qcom,sdm845-bwmon"
EXPECTED_REGS = {
    BWMON_CLUSTER0_PATH: (0x0100C400, 0x600),
    BWMON_CLUSTER1_PATH: (0x0100D400, 0x600),
}
CLUSTER2_BASE_ADDR = 0x0100E400

# Upstream glymur.dtsi cpu_bwmon_opp_table bounds (kB/s)
UPSTREAM_MIN_KBPS = 800_000
UPSTREAM_MAX_KBPS = 21_332_000

# drivers/soc/qcom/icc-bwmon.c sdm845_cpu_bwmon_data constants
SAMPLE_MS = 4
COUNT_UNIT_KB = 64
MAX_THRESHOLD_REG = 0xFFF  # 12-bit F_THRESHOLD_{LOW,MED,HIGH}


def _cstr_list(raw: bytes) -> list[str]:
    if not raw:
        return []
    parts = raw.split(b"\0")
    if parts and parts[-1] == b"":
        parts = parts[:-1]
    return [part.decode("ascii") for part in parts]


def _is_enabled(node: dict[str, bytes], path: str) -> bool:
    if "status" not in node:
        return True
    statuses = _cstr_list(node["status"])
    require(len(statuses) == 1, f"{path}: malformed status property")
    status = statuses[0]
    if status in ("okay", "ok"):
        return True
    if status == "disabled":
        return False
    raise ValueError(f"{path}: unexpected status {status!r}")


def _opp_sort_key(name: str) -> tuple[int, int | str]:
    if name.startswith("opp-") and name[4:].isdigit():
        return (0, int(name[4:]))
    return (1, name)


def _bwmon_threshold(kbps: int) -> int:
    return ((kbps // COUNT_UNIT_KB) * SAMPLE_MS) // 1000


def _collect_phandles(props: dict[str, dict[str, bytes]]) -> dict[int, str]:
    phandles: dict[int, str] = {}
    for path, node in props.items():
        raw = node.get("phandle")
        if raw is not None and len(raw) == 4:
            phandle, = struct.unpack(">I", raw)
            phandles[phandle] = path
    return phandles


def parse_opp_table(props: dict[str, dict[str, bytes]], table_path: str) -> dict:
    """Parse cpu_bwmon_opp_table entries and check hardware/monotonicity invariants."""
    require(table_path in props, f"missing OPP table node {table_path}")
    table = props[table_path]
    compats = _cstr_list(table.get("compatible", b""))
    require("operating-points-v2" in compats,
            f"{table_path}: expected compatible 'operating-points-v2', got {compats}")

    prefix = table_path + "/"
    child_names = sorted(
        (p[len(prefix):] for p in props if p.startswith(prefix) and "/" not in p[len(prefix):]),
        key=_opp_sort_key,
    )
    require(bool(child_names), f"{table_path}: OPP table has no child entries")

    entries = []
    active_kbps: list[int] = []
    disabled_kbps: list[int] = []
    seen_active: set[int] = set()
    prev_numeric_kbps: int | None = None

    for name in child_names:
        child_path = prefix + name
        node = props[child_path]
        require("opp-peak-kBps" in node, f"{child_path}: missing opp-peak-kBps")
        raw_bw = node["opp-peak-kBps"]
        require(len(raw_bw) == 4,
                f"{child_path}: expected 4-byte opp-peak-kBps, got {len(raw_bw)} bytes")
        kbps, = struct.unpack(">I", raw_bw)
        require(kbps > 0, f"{child_path}: opp-peak-kBps must be positive (got {kbps})")
        thres = _bwmon_threshold(kbps)
        require(1 <= thres <= MAX_THRESHOLD_REG,
                f"{child_path}: opp-peak-kBps {kbps} yields threshold {thres} outside 1..{MAX_THRESHOLD_REG}")

        enabled = _is_enabled(node, child_path)
        entries.append({
            "name": name,
            "path": child_path,
            "peak_kbps": kbps,
            "enabled": enabled,
            "threshold": thres,
        })
        if enabled:
            require(kbps not in seen_active,
                    f"{child_path}: duplicate active opp-peak-kBps {kbps}")
            seen_active.add(kbps)
            active_kbps.append(kbps)
            if name.startswith("opp-") and name[4:].isdigit():
                if prev_numeric_kbps is not None:
                    require(kbps > prev_numeric_kbps,
                            f"{child_path}: non-monotonic opp-peak-kBps {kbps} <= {prev_numeric_kbps}")
                prev_numeric_kbps = kbps
        else:
            disabled_kbps.append(kbps)

    require(bool(active_kbps), f"{table_path}: no active OPP entries")
    return {
        "path": table_path,
        "entries": entries,
        "active_kbps": active_kbps,
        "disabled_kbps": disabled_kbps,
        "floor_kbps": min(active_kbps),
        "ceiling_kbps": max(active_kbps),
    }


def _check_bwmon_node(
    props: dict[str, dict[str, bytes]],
    path: str,
    phandles: dict[int, str],
) -> dict:
    require(path in props, f"missing required BWMON node {path}")
    node = props[path]
    require(_is_enabled(node, path), f"{path}: BWMON node must be enabled")

    compats = _cstr_list(node.get("compatible", b""))
    require(EXPECTED_BWMON_COMPAT in compats,
            f"{path}: compatible {compats} missing {EXPECTED_BWMON_COMPAT!r}")

    raw_reg = node.get("reg", b"")
    require(len(raw_reg) == 16, f"{path}: expected 16-byte reg property, got {len(raw_reg)} bytes")
    addr, size = struct.unpack(">QQ", raw_reg)
    require((addr, size) == EXPECTED_REGS[path],
            f"{path}: unexpected reg (0x{addr:x}, 0x{size:x}), expected {EXPECTED_REGS[path]}")

    raw_irq = node.get("interrupts", b"")
    require(len(raw_irq) >= 12 and len(raw_irq) % 4 == 0,
            f"{path}: missing or malformed interrupts property")

    raw_icc = node.get("interconnects", b"")
    require(len(raw_icc) >= 8 and len(raw_icc) % 4 == 0,
            f"{path}: missing or malformed interconnects property")

    raw_opp_ref = node.get("operating-points-v2", b"")
    require(len(raw_opp_ref) == 4,
            f"{path}: missing or malformed operating-points-v2 phandle")
    opp_phandle, = struct.unpack(">I", raw_opp_ref)
    require(opp_phandle in phandles,
            f"{path}: operating-points-v2 phandle 0x{opp_phandle:x} not found in DTB")

    return {
        "path": path,
        "compatible": compats,
        "reg": [addr, size],
        "opp_table_path": phandles[opp_phandle],
    }


def audit_props(
    props: dict[str, dict[str, bytes]],
    *,
    min_floor_kbps: int = UPSTREAM_MIN_KBPS,
    min_ceiling_kbps: int = UPSTREAM_MAX_KBPS,
    max_ceiling_kbps: int = UPSTREAM_MAX_KBPS,
    strict_yoga: bool = False,
) -> dict:
    """Validate Mahua CPU BWMON nodes, cluster2 absence, and OPP floor/ceiling invariants."""
    require("/" in props, "missing root node")
    root_compats = _cstr_list(props["/"].get("compatible", b""))
    require(EXPECTED_BOARD_COMPAT in root_compats,
            f"expected Mahua DTB compatible containing {EXPECTED_BOARD_COMPAT!r}, got {root_compats}")

    if strict_yoga:
        a12["audit"](props)

    require(BWMON_CLUSTER2_PATH not in props,
            f"unexpected cluster2 BWMON node {BWMON_CLUSTER2_PATH} in Mahua DTB")

    for path, node in props.items():
        if not path.startswith("/soc@0/") or path.count("/") != 2:
            continue
        compats = _cstr_list(node.get("compatible", b""))
        if EXPECTED_BWMON_COMPAT in compats or "qcom,glymur-cpu-bwmon" in compats:
            require(path in EXPECTED_REGS, f"unexpected CPU BWMON node {path}")
        raw_reg = node.get("reg", b"")
        if len(raw_reg) == 16:
            addr, _ = struct.unpack(">QQ", raw_reg)
            require(addr != CLUSTER2_BASE_ADDR,
                    f"unexpected cluster2 BWMON register base 0x{addr:x} at {path}")

    phandles = _collect_phandles(props)
    c0 = _check_bwmon_node(props, BWMON_CLUSTER0_PATH, phandles)
    c1 = _check_bwmon_node(props, BWMON_CLUSTER1_PATH, phandles)
    require(c0["opp_table_path"] == c1["opp_table_path"],
            f"cluster0 OPP table {c0['opp_table_path']} != cluster1 OPP table {c1['opp_table_path']}")

    opp = parse_opp_table(props, c0["opp_table_path"])
    floor_kbps = opp["floor_kbps"]
    ceiling_kbps = opp["ceiling_kbps"]

    require(min_floor_kbps <= floor_kbps,
            f"BWMON OPP floor {floor_kbps} kB/s below minimum {min_floor_kbps} kB/s")
    require(floor_kbps <= ceiling_kbps,
            f"BWMON OPP floor {floor_kbps} kB/s exceeds ceiling {ceiling_kbps} kB/s")
    require(min_ceiling_kbps <= ceiling_kbps <= max_ceiling_kbps,
            f"BWMON OPP ceiling {ceiling_kbps} kB/s outside {min_ceiling_kbps}..{max_ceiling_kbps} kB/s")

    return {
        "board_compatible": root_compats,
        "cluster0": c0,
        "cluster1": c1,
        "cluster2_absent": True,
        "opp_table": opp,
        "floor_kbps": floor_kbps,
        "ceiling_kbps": ceiling_kbps,
    }


def audit_dtb(dtb_path: Path, **kwargs) -> dict:
    """Read a compiled DTB file and run audit_props()."""
    data = dtb_path.read_bytes()
    require(len(data) >= 40, f"{dtb_path}: file too small to be a DTB")
    magic, = struct.unpack_from(">I", data, 0)
    require(magic == 0xD00DFEED, f"{dtb_path}: invalid FDT magic 0x{magic:08x}")
    props = parse_fdt(data)
    return audit_props(props, **kwargs)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Audit a compiled Mahua DTB for BWMON cluster nodes and OPP floor/ceiling invariants."
    )
    ap.add_argument("dtb", type=Path, help="Path to compiled Mahua .dtb file")
    ap.add_argument("--min-floor-kbps", type=int, default=UPSTREAM_MIN_KBPS,
                    help=f"Minimum allowed active opp-peak-kBps floor (default: {UPSTREAM_MIN_KBPS})")
    ap.add_argument("--min-ceiling-kbps", type=int, default=UPSTREAM_MAX_KBPS,
                    help=f"Minimum allowed active opp-peak-kBps ceiling (default: {UPSTREAM_MAX_KBPS})")
    ap.add_argument("--max-ceiling-kbps", type=int, default=UPSTREAM_MAX_KBPS,
                    help=f"Maximum allowed active opp-peak-kBps ceiling (default: {UPSTREAM_MAX_KBPS})")
    ap.add_argument("--strict-yoga", action="store_true",
                    help="Also run full audit-v12 Yoga 83QR Mahua CPU/GPIO/GENI checks")
    ap.add_argument("--json", action="store_true", help="Print structured JSON report")
    args = ap.parse_args(argv)

    try:
        report = audit_dtb(
            args.dtb,
            min_floor_kbps=args.min_floor_kbps,
            min_ceiling_kbps=args.min_ceiling_kbps,
            max_ceiling_kbps=args.max_ceiling_kbps,
            strict_yoga=args.strict_yoga,
        )
    except (OSError, ValueError, struct.error) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        opp = report["opp_table"]
        print(
            f"Mahua BWMON DTB OK: cluster0+cluster1 present, cluster2 absent, "
            f"{len(opp['active_kbps'])} active OPPs "
            f"(floor={report['floor_kbps']} kB/s, ceiling={report['ceiling_kbps']} kB/s) "
            f"at {opp['path']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
