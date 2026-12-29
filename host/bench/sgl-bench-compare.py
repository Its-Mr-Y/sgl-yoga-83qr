#!/usr/bin/env python3
"""Compare sgl-hw-bench JSON snapshots and render a Markdown delta table.

Supports comparing two or more ``sgl-hw-bench/v1`` JSON telemetry snapshots
(e.g. baseline v1.8 vs battery-pm vs bwmon-perf) across battery Watt draw,
RPMH/CPUidle sleep residency, CPU cluster0/1 clocks & compute, peak thermals,
DDR/LLCC RAM bandwidth (GB/s), NVMe read throughput (MB/s), and USB-C/audio
device counts.

Zero external dependencies (Python 3.12+ standard library only).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

EXPECTED_SCHEMA = "sgl-hw-bench/v1"


@dataclass(frozen=True)
class MetricSpec:
    """Definition of a comparable metric extracted from an sgl-hw-bench report."""

    key: str
    label: str
    unit: str
    direction: str  # "lower" | "higher" | "info"
    precision: int = 2
    core: bool = True


METRIC_SPECS: tuple[MetricSpec, ...] = (
    MetricSpec("battery_power_w", "Battery Power (mean)", "W", "lower", precision=2, core=True),
    MetricSpec("battery_energy_w", "Battery Power (energy Δ)", "W", "lower", precision=2, core=False),
    MetricSpec("rpmh_aosd_pct", "RPMH AOSD Sleep", "%", "higher", precision=2, core=True),
    MetricSpec("rpmh_cxsd_pct", "RPMH CXSD Sleep", "%", "higher", precision=2, core=True),
    MetricSpec("rpmh_ddrd_pct", "RPMH DDRD Sleep", "%", "higher", precision=2, core=False),
    MetricSpec("cpuidle_c0_deep_pct", "Cluster0 Deep Idle", "%", "higher", precision=2, core=False),
    MetricSpec("cpuidle_c1_deep_pct", "Cluster1 Deep Idle", "%", "higher", precision=2, core=False),
    MetricSpec("cpu_cluster0_mhz", "CPU Cluster0 Clock", "MHz", "info", precision=1, core=True),
    MetricSpec("cpu_cluster1_mhz", "CPU Cluster1 Clock", "MHz", "info", precision=1, core=True),
    MetricSpec("cpu_busy_pct", "CPU Total Busy", "%", "info", precision=2, core=False),
    MetricSpec("cpu_c0_compute_mb_s", "Cluster0 Compute", "MB/s", "higher", precision=1, core=False),
    MetricSpec("cpu_c1_compute_mb_s", "Cluster1 Compute", "MB/s", "higher", precision=1, core=False),
    MetricSpec("peak_temp_c", "Peak Temp (All Zones)", "°C", "lower", precision=2, core=True),
    MetricSpec("peak_cpu_temp_c", "Peak CPU Temp", "°C", "lower", precision=2, core=True),
    MetricSpec("mean_temp_c", "Mean Thermal Temp", "°C", "lower", precision=2, core=False),
    MetricSpec("ram_ddr_gb_s", "RAM DDR Copy", "GB/s", "higher", precision=2, core=True),
    MetricSpec("ram_ddr_traffic_gb_s", "RAM DDR Traffic", "GB/s", "higher", precision=2, core=False),
    MetricSpec("ram_llcc_gb_s", "RAM LLCC Copy", "GB/s", "higher", precision=2, core=True),
    MetricSpec("bwmon_cur_mhz", "BWMON Cur Freq", "MHz", "info", precision=1, core=False),
    MetricSpec("nvme_read_mb_s", "NVMe Seq Read", "MB/s", "higher", precision=1, core=True),
    MetricSpec("nvme_latency_ms", "NVMe Chunk Latency", "ms", "lower", precision=3, core=False),
    MetricSpec("usbc_ports", "USB-C Ports", "count", "higher", precision=0, core=False),
    MetricSpec("audio_cards", "Audio Cards", "count", "higher", precision=0, core=False),
)


def _as_float(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        fval = float(value)
        if math.isfinite(fval):
            return fval
    return None


def _get_nested(obj: Any, *keys: str) -> Any:
    cur = obj
    for key in keys:
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return None
    return cur


def _extract_cluster_mhz(report: dict[str, Any], cluster_name: str) -> float | None:
    policies = _get_nested(report, "cpu", "policies")
    if not isinstance(policies, dict):
        return None
    freqs: list[float] = []
    for pol in policies.values():
        if not isinstance(pol, dict):
            continue
        cluster = pol.get("cluster")
        if cluster is None:
            related = pol.get("related_cpus")
            if isinstance(related, list) and related and all(isinstance(c, int) for c in related):
                if max(related) < 6:
                    cluster = "cluster0"
                elif min(related) >= 6 and max(related) < 12:
                    cluster = "cluster1"
        if cluster == cluster_name:
            mhz = _as_float(pol.get("cur_mhz"))
            if mhz is not None:
                freqs.append(mhz)
    if not freqs:
        return None
    return round(sum(freqs) / len(freqs), 2)


def _extract_deep_idle_pct(report: dict[str, Any], cluster_name: str) -> float | None:
    states = _get_nested(report, "sleep", "cpuidle_residency_pct", cluster_name)
    if not isinstance(states, dict) or not states:
        return None
    if "oryon-pc" in states:
        return _as_float(states["oryon-pc"])
    deep_vals = [
        v for k, raw in states.items()
        if str(k).lower() != "wfi" and (v := _as_float(raw)) is not None
    ]
    if not deep_vals:
        return None
    return round(sum(deep_vals), 2)


def _extract_bwmon_mhz(report: dict[str, Any]) -> float | None:
    entries = _get_nested(report, "memory", "devfreq_bwmon")
    if not isinstance(entries, list):
        return None
    hz_vals = [
        hz for entry in entries
        if isinstance(entry, dict) and (hz := _as_float(entry.get("cur_freq_hz"))) is not None
    ]
    if not hz_vals:
        return None
    return round(max(hz_vals) / 1_000_000.0, 2)


def extract_snapshot_metrics(report: dict[str, Any]) -> dict[str, float | None]:
    """Extract normalized numeric metrics from an sgl-hw-bench/v1 JSON snapshot."""
    power_w = _as_float(_get_nested(report, "power", "mean_power_w"))
    if power_w is None:
        power_w = _as_float(_get_nested(report, "power", "primary_battery", "power_w"))

    ddr_copy_mb_s = _as_float(
        _get_nested(report, "memory", "bandwidth_benchmark", "ddr_working_set", "copy_mb_s")
    )
    ddr_traffic_mb_s = _as_float(
        _get_nested(report, "memory", "bandwidth_benchmark", "ddr_working_set", "dram_traffic_mb_s")
    )
    llcc_copy_mb_s = _as_float(
        _get_nested(report, "memory", "bandwidth_benchmark", "llcc_working_set", "copy_mb_s")
    )

    return {
        "battery_power_w": power_w,
        "battery_energy_w": _as_float(_get_nested(report, "power", "energy_delta_power_w")),
        "rpmh_aosd_pct": _as_float(
            _get_nested(report, "sleep", "rpmh", "domains", "aosd", "residency_pct")
        ),
        "rpmh_cxsd_pct": _as_float(
            _get_nested(report, "sleep", "rpmh", "domains", "cxsd", "residency_pct")
        ),
        "rpmh_ddrd_pct": _as_float(
            _get_nested(report, "sleep", "rpmh", "domains", "ddrd", "residency_pct")
        ),
        "cpuidle_c0_deep_pct": _extract_deep_idle_pct(report, "cluster0"),
        "cpuidle_c1_deep_pct": _extract_deep_idle_pct(report, "cluster1"),
        "cpu_cluster0_mhz": _extract_cluster_mhz(report, "cluster0"),
        "cpu_cluster1_mhz": _extract_cluster_mhz(report, "cluster1"),
        "cpu_busy_pct": _as_float(_get_nested(report, "cpu", "utilization", "total_busy_pct")),
        "cpu_c0_compute_mb_s": _as_float(
            _get_nested(report, "cpu", "compute_benchmark", "cluster0_oryon_2_2", "throughput_mb_s")
        ),
        "cpu_c1_compute_mb_s": _as_float(
            _get_nested(report, "cpu", "compute_benchmark", "cluster1_oryon_2_1", "throughput_mb_s")
        ),
        "peak_temp_c": _as_float(_get_nested(report, "thermals", "end", "max_temp_c")),
        "peak_cpu_temp_c": _as_float(_get_nested(report, "thermals", "end", "cpu_max_temp_c")),
        "mean_temp_c": _as_float(_get_nested(report, "thermals", "end", "mean_temp_c")),
        "ram_ddr_gb_s": round(ddr_copy_mb_s / 1000.0, 4) if ddr_copy_mb_s is not None else None,
        "ram_ddr_traffic_gb_s": (
            round(ddr_traffic_mb_s / 1000.0, 4) if ddr_traffic_mb_s is not None else None
        ),
        "ram_llcc_gb_s": round(llcc_copy_mb_s / 1000.0, 4) if llcc_copy_mb_s is not None else None,
        "bwmon_cur_mhz": _extract_bwmon_mhz(report),
        "nvme_read_mb_s": _as_float(_get_nested(report, "nvme", "read_benchmark", "read_mb_s")),
        "nvme_latency_ms": _as_float(
            _get_nested(report, "nvme", "read_benchmark", "avg_chunk_latency_ms")
        ),
        "usbc_ports": _as_float(_get_nested(report, "usbc", "port_count")),
        "audio_cards": _as_float(_get_nested(report, "audio", "card_count")),
    }


def extract_snapshot_meta(report: dict[str, Any], label: str, path: str | None = None) -> dict[str, Any]:
    """Extract concise non-PII metadata from an sgl-hw-bench snapshot."""
    preflight = report.get("preflight")
    pf = preflight if isinstance(preflight, dict) else {}
    online_cpus = pf.get("online_cpus")
    return {
        "label": label,
        "path": path,
        "schema": report.get("schema"),
        "mode": report.get("mode"),
        "timestamp_utc": report.get("timestamp_utc"),
        "hardware_verified": bool(report.get("hardware_verified", False)),
        "preflight_verified": bool(pf.get("verified", False)),
        "online_cpu_count": len(online_cpus) if isinstance(online_cpus, list) else None,
        "gpio65_ec_reset_reserved": pf.get("gpio65_ec_reset_reserved"),
        "board_model": pf.get("board_model"),
    }


def load_snapshot(path: Path, *, allow_unknown_schema: bool = False) -> dict[str, Any]:
    """Load and validate an sgl-hw-bench JSON snapshot file."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Unable to read snapshot {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"Snapshot {path} must contain a JSON object")

    schema = data.get("schema")
    if schema != EXPECTED_SCHEMA and not allow_unknown_schema:
        print(
            f"WARNING: {path} has schema {schema!r} (expected {EXPECTED_SCHEMA!r}); "
            "continuing best-effort extraction",
            file=sys.stderr,
        )
    return data


def _classify_delta(
    spec: MetricSpec,
    base_val: float | None,
    target_val: float | None,
    *,
    unchanged_pct: float,
    regression_pct: float,
) -> dict[str, Any]:
    if base_val is None or target_val is None:
        return {
            "base": base_val,
            "target": target_val,
            "delta": None,
            "delta_pct": None,
            "status": "missing",
            "strict_regression": False,
        }

    delta = round(target_val - base_val, max(spec.precision + 2, 4))
    if abs(base_val) > 1e-12:
        delta_pct: float | None = round((delta / base_val) * 100.0, 2)
    elif abs(delta) <= 1e-12:
        delta_pct = 0.0
    else:
        delta_pct = None

    if spec.direction == "info":
        status = "info"
        strict_regression = False
    elif abs(delta) <= 1e-9 or (delta_pct is not None and abs(delta_pct) < unchanged_pct):
        status = "unchanged"
        strict_regression = False
    elif (spec.direction == "higher" and delta > 0) or (spec.direction == "lower" and delta < 0):
        status = "improved"
        strict_regression = False
    else:
        status = "regressed"
        strict_regression = delta_pct is None or abs(delta_pct) >= regression_pct

    return {
        "base": base_val,
        "target": target_val,
        "delta": delta,
        "delta_pct": delta_pct,
        "status": status,
        "strict_regression": strict_regression,
    }


def _default_labels(paths: list[Path], reports: list[dict[str, Any]]) -> list[str]:
    labels: list[str] = []
    seen: dict[str, int] = {}
    for path, rep in zip(paths, reports):
        stem = path.stem or "snapshot"
        if stem in seen:
            seen[stem] += 1
            mode = rep.get("mode")
            suffix = str(mode) if mode else str(seen[stem])
            candidate = f"{stem} ({suffix})"
            if candidate in seen:
                candidate = f"{stem} #{seen[stem]}"
            seen[candidate] = 1
            labels.append(candidate)
        else:
            seen[stem] = 1
            labels.append(stem)
    return labels


def compare_snapshots(
    reports: list[dict[str, Any]],
    *,
    labels: list[str] | None = None,
    paths: list[str] | None = None,
    unchanged_pct: float = 2.0,
    regression_pct: float = 5.0,
) -> dict[str, Any]:
    """Compare two or more sgl-hw-bench snapshots against the first (baseline) snapshot."""
    if len(reports) < 2:
        raise ValueError("At least two snapshots are required for comparison")

    if labels is None:
        labels = [
            "base" if idx == 0 else (f"target" if len(reports) == 2 else f"target_{idx}")
            for idx in range(len(reports))
        ]
    if len(labels) != len(reports):
        raise ValueError("Number of labels must match number of snapshots")

    path_list = paths if paths is not None else [None] * len(reports)
    metas = [
        extract_snapshot_meta(rep, lbl, p)
        for rep, lbl, p in zip(reports, labels, path_list)
    ]
    extracted = [extract_snapshot_metrics(rep) for rep in reports]

    rows: list[dict[str, Any]] = []
    strict_regressions: list[dict[str, str]] = []

    for spec in METRIC_SPECS:
        values = [m[spec.key] for m in extracted]
        base_val = values[0]
        comparisons: list[dict[str, Any]] = []
        for idx in range(1, len(values)):
            comp = _classify_delta(
                spec,
                base_val,
                values[idx],
                unchanged_pct=unchanged_pct,
                regression_pct=regression_pct,
            )
            comp["label"] = labels[idx]
            comparisons.append(comp)
            if comp["strict_regression"]:
                strict_regressions.append(
                    {
                        "target": labels[idx],
                        "metric": spec.label,
                        "key": spec.key,
                    }
                )

        rows.append(
            {
                "key": spec.key,
                "label": spec.label,
                "unit": spec.unit,
                "direction": spec.direction,
                "precision": spec.precision,
                "core": spec.core,
                "values": values,
                "comparisons": comparisons,
            }
        )

    return {
        "schema": EXPECTED_SCHEMA,
        "unchanged_threshold_pct": unchanged_pct,
        "regression_threshold_pct": regression_pct,
        "snapshots": metas,
        "metrics": rows,
        "strict_regressions": strict_regressions,
    }


def _fmt_num(value: float | None, precision: int, signed: bool = False) -> str:
    if value is None:
        return "—"
    if precision == 0:
        ival = round(value)
        if ival == 0:
            return "0"
        return f"{ival:+d}" if signed else f"{ival:d}"
    rounded = round(value, precision)
    if rounded == 0.0:
        return f"{0.0:.{precision}f}"
    fmt = f"{{:{'+' if signed else ''}.{precision}f}}"
    return fmt.format(rounded)


def _fmt_pct(pct: float | None) -> str:
    if pct is None:
        return "—"
    rounded = round(pct, 1)
    if rounded == 0.0:
        return "0.0%"
    return f"{rounded:+.1f}%"


def _fmt_status(status: str) -> str:
    mapping = {
        "improved": "Improved",
        "regressed": "Regressed",
        "unchanged": "Unchanged",
        "info": "Info",
        "missing": "N/A",
    }
    return mapping.get(status, status)


def _escape_md(text: str) -> str:
    return text.replace("|", "\\|")


def render_markdown(
    comparison: dict[str, Any],
    *,
    title: str | None = None,
    include_all: bool = False,
) -> str:
    """Render a crisp GitHub-Flavored Markdown delta table from a comparison dict."""
    snaps: list[dict[str, Any]] = comparison["snapshots"]
    rows: list[dict[str, Any]] = comparison["metrics"]
    lines: list[str] = []

    heading = title or f"Hardware Telemetry Delta: {' vs '.join(s['label'] for s in snaps)}"
    lines.append(f"## {heading}")
    lines.append("")

    # Snapshot metadata summary
    lines.append("| Snapshot | Mode | Timestamp (UTC) | Verified | CPUs | GPIO 65 Guard |")
    lines.append("| --- | --- | --- | --- | ---: | --- |")
    for s in snaps:
        mode = str(s.get("mode") or "—")
        ts = str(s.get("timestamp_utc") or "—")
        if s.get("hardware_verified"):
            ver = "Hardware"
        elif s.get("preflight_verified"):
            ver = "Preflight (mock/sim)"
        else:
            ver = "Unverified"
        cpus = str(s["online_cpu_count"]) if s.get("online_cpu_count") is not None else "—"
        gpio65 = (
            "Reserved"
            if s.get("gpio65_ec_reset_reserved") is True
            else ("MISSING" if s.get("gpio65_ec_reset_reserved") is False else "—")
        )
        lines.append(
            f"| {_escape_md(str(s['label']))} | {_escape_md(mode)} | {_escape_md(ts)} "
            f"| {ver} | {cpus} | {gpio65} |"
        )
    lines.append("")

    visible_rows = [
        row for row in rows
        if include_all or any(v is not None for v in row["values"])
    ]

    if len(snaps) == 2:
        base_lbl = _escape_md(str(snaps[0]["label"]))
        tgt_lbl = _escape_md(str(snaps[1]["label"]))
        headers = ["Metric", "Unit", base_lbl, tgt_lbl, "Delta", "Delta %", "Status"]
        aligns = ["---", "---", "---:", "---:", "---:", "---:", "---"]
        table_rows: list[list[str]] = []
        for row in visible_rows:
            prec = int(row["precision"])
            comp = row["comparisons"][0]
            delta_str = _fmt_num(comp["delta"], prec, signed=True)
            pct_str = _fmt_pct(comp["delta_pct"])
            table_rows.append(
                [
                    row["label"],
                    row["unit"],
                    _fmt_num(comp["base"], prec),
                    _fmt_num(comp["target"], prec),
                    delta_str,
                    pct_str,
                    _fmt_status(comp["status"]),
                ]
            )
    else:
        base_lbl = _escape_md(str(snaps[0]["label"]))
        headers = ["Metric", "Unit", base_lbl]
        aligns = ["---", "---", "---:"]
        for snap in snaps[1:]:
            lbl = _escape_md(str(snap["label"]))
            headers.extend([lbl, f"Δ vs {base_lbl}"])
            aligns.extend(["---:", "---:"])
        table_rows = []
        for row in visible_rows:
            prec = int(row["precision"])
            cells = [row["label"], row["unit"], _fmt_num(row["values"][0], prec)]
            for comp in row["comparisons"]:
                val_str = _fmt_num(comp["target"], prec)
                if comp["delta"] is None:
                    delta_cell = "—"
                else:
                    d_str = _fmt_num(comp["delta"], prec, signed=True)
                    p_str = _fmt_pct(comp["delta_pct"])
                    tag = ""
                    if comp["status"] == "improved":
                        tag = " (+)"
                    elif comp["status"] == "regressed":
                        tag = " (!)"
                    delta_cell = f"{d_str} ({p_str}){tag}" if p_str != "—" else f"{d_str}{tag}"
                cells.extend([val_str, delta_cell])
            table_rows.append(cells)

    if not table_rows:
        lines.append("_No comparable metrics present in the supplied snapshots._")
    else:
        widths = [
            max(len(headers[c]), *(len(r[c]) for r in table_rows))
            for c in range(len(headers))
        ]

        def fmt_row(cols: list[str]) -> str:
            padded = []
            for idx, col in enumerate(cols):
                if aligns[idx].endswith(":"):
                    padded.append(col.rjust(widths[idx]))
                else:
                    padded.append(col.ljust(widths[idx]))
            return "| " + " | ".join(padded) + " |"

        sep_cells = []
        for idx, al in enumerate(aligns):
            if al.endswith(":"):
                sep_cells.append("-" * max(widths[idx] - 1, 2) + ":")
            else:
                sep_cells.append("-" * max(widths[idx], 3))

        lines.append(fmt_row(headers))
        lines.append("| " + " | ".join(sep_cells) + " |")
        for r in table_rows:
            lines.append(fmt_row(r))

    lines.append("")

    # Concise verdict footer
    improved_count = sum(
        1 for r in visible_rows for c in r["comparisons"] if c["status"] == "improved"
    )
    regressed_items = [
        f"{c['label']}: {r['label']} ({_fmt_pct(c['delta_pct'])})"
        for r in visible_rows
        for c in r["comparisons"]
        if c["status"] == "regressed"
    ]
    strict_regs = comparison.get("strict_regressions", [])
    threshold = comparison.get("regression_threshold_pct", 5.0)

    lines.append(
        f"**Summary:** {improved_count} improved, {len(regressed_items)} regressed "
        f"(strict threshold: {threshold:.1f}%)."
    )
    if regressed_items:
        lines.append(f"**Regressions:** {'; '.join(regressed_items)}")
    if strict_regs:
        lines.append(
            f"**Gate:** FAIL ({len(strict_regs)} regression(s) >= {threshold:.1f}%)."
        )
    else:
        lines.append("**Gate:** PASS (no directional regressions above threshold).")

    if any(not s["hardware_verified"] for s in snaps):
        lines.append(
            "> Note: At least one snapshot has `hardware_verified=false` "
            "(mock or non-83QR capture); do not treat as physical Yoga Slim 7x 83QR data."
        )

    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser for sgl-bench-compare."""
    parser = argparse.ArgumentParser(
        prog="sgl-bench-compare",
        description=(
            "Compare two or more sgl-hw-bench JSON snapshots and print a Markdown delta table."
        ),
    )
    parser.add_argument(
        "snapshots",
        nargs="+",
        type=Path,
        help="Snapshot JSON files: BASE TARGET [TARGET2 ...]",
    )
    parser.add_argument(
        "--labels",
        nargs="+",
        default=None,
        help="Optional display labels matching the snapshots order (e.g. v1.8 battery-pm bwmon-perf)",
    )
    parser.add_argument(
        "--title",
        default=None,
        help="Custom Markdown H2 heading for the comparison report",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        dest="include_all",
        help="Include metrics that are missing/null across all snapshots",
    )
    parser.add_argument(
        "--unchanged-pct",
        type=float,
        default=2.0,
        help="Percent delta below which a metric is classified as Unchanged (default: 2.0)",
    )
    parser.add_argument(
        "--regression-pct",
        type=float,
        default=5.0,
        help="Percent regression threshold for --strict exit code 1 (default: 5.0)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 1 if any directional metric regresses >= --regression-pct",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured comparison JSON instead of Markdown",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Write rendered Markdown (or JSON with --json) to FILE",
    )
    parser.add_argument(
        "--allow-unknown-schema",
        action="store_true",
        help="Suppress schema warning if snapshot schema differs from sgl-hw-bench/v1",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if len(args.snapshots) < 2:
        parser.error("Provide at least two JSON snapshot files (BASE TARGET [TARGET2 ...])")

    if args.labels is not None and len(args.labels) != len(args.snapshots):
        parser.error(
            f"--labels count ({len(args.labels)}) must match snapshots count ({len(args.snapshots)})"
        )

    if args.unchanged_pct < 0 or args.regression_pct < 0:
        parser.error("--unchanged-pct and --regression-pct must be non-negative")

    try:
        reports = [
            load_snapshot(p, allow_unknown_schema=args.allow_unknown_schema)
            for p in args.snapshots
        ]
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    labels = args.labels if args.labels is not None else _default_labels(args.snapshots, reports)
    comparison = compare_snapshots(
        reports,
        labels=labels,
        paths=[str(p) for p in args.snapshots],
        unchanged_pct=args.unchanged_pct,
        regression_pct=args.regression_pct,
    )

    if args.json:
        output = json.dumps(comparison, indent=2) + "\n"
    else:
        output = render_markdown(
            comparison,
            title=args.title,
            include_all=args.include_all,
        )

    if args.out is not None:
        args.out.write_text(output, encoding="utf-8", newline="\n")
    sys.stdout.write(output)

    if args.strict and comparison["strict_regressions"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
