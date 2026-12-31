#!/usr/bin/env python3
"""
Space Grade Linux — Conflict-Detecting Multi-Overlay "Super-DTB" Composer.

Compiles an ordered stack of Device Tree Overlays (.dtso) against a Mahua 83QR
base DTB, detects silent cross-overlay property conflicts BEFORE applying via
`fdtoverlay`, verifies every hard hardware-safety invariant on the composed
Super-DTB, and emits a reproducible SHA-256 flight build manifest + node diff.

Safety invariants enforced on the composed Super-DTB:
  1. Board compatible == ("lenovo,yoga-slim7x-gen11", "qcom,mahua").
  2. Exact 12-core X2E-80-100 Mahua topology (2 clusters x 6 cores, zero cluster2 PMICs).
  3. TLMM GPIO 65 EC reset reservation (<4 4 10 2 44 4 65 1>) preserved verbatim.
  4. Zero dual-enabled shared-address GENI siblings.
  5. Thermal critical shutdown trips preserved <= 115000 mC (115 C) and >= 75000 mC.
  6. Regulator voltage ranges valid (min <= max, <= 5.5 V) and never mutated silently.
  7. Zero overlapping /reserved-memory physical intervals!
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
AUDIT_V12 = HERE / "audit-v12.py"
IOMEM_MOD = HERE / "sgl-iomem-carveout.py"

FRAGMENT_RE = re.compile(r"^\s*(&[A-Za-z0-9_]+|target-path\s*=\s*\"([^\"]+)\")\s*\{?", re.M)
PROP_ASSIGN_RE = re.compile(r"^\s*([A-Za-z0-9,#._-]+)\s*=\s*([^;]+);", re.M)
SUPPLY_PROP_RE = re.compile(r"-supply$|^regulator-(min|max)-microvolt$")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_overlay_touches(dtso_path: Path) -> dict[str, dict[str, str]]:
    """
    Lightweight static analyzer extracting `{target_label_or_path: {prop_name: raw_val}}`
    from a .dtso source file to catch silent cross-overlay conflicts before merging.
    """
    txt = dtso_path.read_text(encoding="utf-8", errors="replace")
    # Strip C block comments, line comments, and preprocessor directives
    txt = re.sub(r"/\*.*?\*/", "", txt, flags=re.S)
    txt = re.sub(r"//[^\n]*", "", txt)
    txt = "\n".join(ln for ln in txt.splitlines() if not ln.lstrip().startswith("#"))
    # Normalize braces/semicolons onto statement boundaries so single-line nodes work too
    txt = re.sub(r"\{", "{\n", txt)
    txt = re.sub(r"\};?", "\n}\n", txt)
    txt = re.sub(r";", ";\n", txt)

    touches: dict[str, dict[str, str]] = {}
    lines = txt.splitlines()
    stack: list[str] = []
    cur_target: str | None = None

    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("/dts-v1/") or s.startswith("/plugin/"):
            continue

        if s == "}":
            if stack:
                stack.pop()
            if not stack:
                cur_target = None
            continue

        # Target-path fragment syntax: target-path = "/reserved-memory";
        m_tp = re.match(r'^target-path\s*=\s*"([^"]+)"\s*;', s)
        if m_tp:
            cur_target = m_tp.group(1)
            touches.setdefault(cur_target, {})
            continue

        # Label override syntax: &label {
        m_lbl = re.match(r"^(&[A-Za-z0-9_]+)\s*\{$", s)
        if m_lbl:
            cur_target = m_lbl.group(1)
            stack.append(cur_target)
            touches.setdefault(cur_target, {})
            continue

        # Named child node inside current target: child_node: name@addr {
        m_child = re.match(r"^(?:[A-Za-z0-9_]+\s*:\s*)?([A-Za-z0-9_,@./-]+)\s*\{$", s)
        if m_child:
            name = m_child.group(1)
            if name == "__overlay__" and cur_target:
                stack.append(cur_target)
            elif name.startswith("fragment@") or name == "/":
                stack.append(name)
            elif stack and stack[-1] not in ("/", "fragment@0") and not stack[-1].startswith("fragment@"):
                parent = stack[-1]
                child_key = f"{parent}/{name}"
                stack.append(child_key)
                touches.setdefault(child_key, {})
            else:
                stack.append(name)
            continue

        # Property assignment or boolean flag
        if stack:
            target = stack[-1]
            if not target.startswith("fragment@") and target != "/":
                m_prop = re.match(r"^([A-Za-z0-9,#._-]+)\s*=\s*(.+?)\s*;$", s)
                if m_prop:
                    touches.setdefault(target, {})[m_prop.group(1)] = " ".join(m_prop.group(2).split())
                else:
                    m_bool = re.match(r"^([A-Za-z0-9,#._-]+)\s*;$", s)
                    if m_bool and not m_bool.group(1).startswith("/"):
                        touches.setdefault(target, {})[m_bool.group(1)] = "<true>"

    return {k: v for k, v in touches.items() if v}


def detect_overlay_conflicts(overlays: list[Path]) -> list[dict]:
    """
    Detect any property touched by 2+ overlays with different values, flagging
    regulator/supply/status/OPP conflicts with explicit severity.
    """
    seen: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for ov in overlays:
        touches = parse_overlay_touches(ov)
        for target, props in touches.items():
            for prop, val in props.items():
                seen.setdefault((target, prop), []).append((ov.name, val))

    conflicts: list[dict] = []
    for (target, prop), writers in sorted(seen.items()):
        if len(writers) < 2:
            continue
        unique_vals = {v for _, v in writers}
        if len(unique_vals) == 1:
            severity = "REDUNDANT"
        elif SUPPLY_PROP_RE.search(prop) or prop in ("status", "reg", "gpio-reserved-ranges"):
            severity = "HIGH"
        else:
            severity = "MEDIUM"
        conflicts.append({
            "severity": severity,
            "target": target,
            "property": prop,
            "writers": [{"overlay": o, "value": v} for o, v in writers],
        })
    return conflicts


def find_cpp() -> str:
    for cand in ("cpp-13", "cpp", "gcc"):
        p = shutil.which(cand)
        if p:
            return p
    raise FileNotFoundError("No C preprocessor (cpp-13, cpp, or gcc) found on PATH")


def compile_dtso(dtso: Path, out_dtbo: Path, inc_dirs: list[Path]) -> None:
    cpp = find_cpp()
    dtc = shutil.which("dtc")
    if not dtc:
        raise FileNotFoundError("dtc not found on PATH")
    pp = out_dtbo.with_suffix(".pp")
    cpp_cmd = [cpp]
    if Path(cpp).name.startswith("gcc"):
        cpp_cmd.append("-E")
    cpp_cmd += ["-nostdinc"]
    for d in [dtso.parent, *inc_dirs]:
        cpp_cmd += ["-I", str(d)]
    cpp_cmd += ["-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(dtso), "-o", str(pp)]
    r1 = subprocess.run(cpp_cmd, capture_output=True, text=True)
    if r1.returncode != 0:
        raise RuntimeError(f"cpp failed on {dtso.name}: {r1.stderr[-800:]}")

    dtc_cmd = [dtc, "-I", "dts", "-O", "dtb", "-@", "-o", str(out_dtbo), str(pp)]
    r2 = subprocess.run(dtc_cmd, capture_output=True, text=True)
    if r2.returncode != 0:
        raise RuntimeError(f"dtc failed on {dtso.name}: {r2.stderr[-800:]}")


def audit_composed_dtb(
    dtb_bytes: bytes,
    base_dtb_bytes: bytes,
    allow_regulator_changes: bool = False,
) -> dict:
    """Run full safety audit + structural node/property delta against base DTB."""
    a12 = runpy.run_path(str(AUDIT_V12))
    iom = runpy.run_path(str(IOMEM_MOD))
    errors: list[str] = []
    warnings: list[str] = []

    base_props = a12["nodes"](base_dtb_bytes)
    new_props = a12["nodes"](dtb_bytes)

    try:
        with contextlib.redirect_stdout(io.StringIO()):
            a12["audit"](new_props)
    except Exception as e:
        errors.append(f"audit-v12 failed: {e}")

    # Phantom cluster2 PMIC guard
    spmi0 = "/soc@0/arbiter@c400000/spmi@c426000"
    for bad in ("pmic@3", "pmic@8", "pmic@9"):
        if f"{spmi0}/{bad}" in new_props:
            errors.append(f"Phantom cluster2 PMIC present: {spmi0}/{bad}")

    # Thermal critical trip guard (<= 115000 mC)
    crit_count = 0
    for path, node in new_props.items():
        if "/thermal-zones/" in path and node.get("type") == b"critical\0":
            if "temperature" in node and len(node["temperature"]) == 4:
                temp_mc = struct.unpack(">I", node["temperature"])[0]
                crit_count += 1
                if temp_mc > 115000:
                    errors.append(f"Thermal critical trip exceeded 115 C ({temp_mc} mC) at {path}")
                if temp_mc < 75000:
                    errors.append(f"Suspiciously low critical trip ({temp_mc} mC) at {path}")

    # Regulator voltage guard (never raise above base or invert min/max)
    for path, node in new_props.items():
        for k in ("regulator-min-microvolt", "regulator-max-microvolt"):
            if k in node and len(node[k]) == 4:
                uv = struct.unpack(">I", node[k])[0]
                if uv > 5500000:
                    errors.append(f"Unsafe regulator voltage {uv} uV ({k}) at {path}")
                if path in base_props and k in base_props[path] and len(base_props[path][k]) == 4:
                    base_uv = struct.unpack(">I", base_props[path][k])[0]
                    if uv != base_uv:
                        msg = f"Regulator voltage mutated at {path} ({k}: {base_uv} -> {uv} uV)"
                        if allow_regulator_changes:
                            warnings.append(msg)
                        else:
                            errors.append(msg)
        if "regulator-min-microvolt" in node and "regulator-max-microvolt" in node:
            lo = struct.unpack(">I", node["regulator-min-microvolt"])[0]
            hi = struct.unpack(">I", node["regulator-max-microvolt"])[0]
            if lo > hi:
                errors.append(f"Inverted regulator range {lo} > {hi} at {path}")

    # /reserved-memory mathematical non-overlap proof
    rm_regions = iom["parse_reserved_memory_from_dtb"](dtb_bytes)
    rm_overlaps = iom["find_reserved_memory_overlaps"](rm_regions)
    for ov in rm_overlaps:
        errors.append(f"/reserved-memory overlap: {ov}")

    # Compute exact structural delta vs base DTB
    added_nodes = sorted(set(new_props) - set(base_props))
    removed_nodes = sorted(set(base_props) - set(new_props))
    changed_props: list[str] = []
    for path in sorted(set(new_props) & set(base_props)):
        if path == "/__symbols__" or path == "/__fixups__" or path == "/__local_fixups__":
            continue
        bp, np = base_props[path], new_props[path]
        for k in sorted(set(bp) | set(np)):
            if k in ("phandle", "linux,phandle"):
                continue
            if bp.get(k) != np.get(k):
                changed_props.append(f"{path}:{k}")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "thermal_critical_trips_verified": crit_count,
        "reserved_memory_regions_verified": len(rm_regions),
        "added_nodes": added_nodes,
        "removed_nodes": removed_nodes,
        "changed_properties": changed_props,
    }


def compose(
    base_dtb: Path,
    overlays: list[Path],
    out_dtb: Path,
    inc_dirs: list[Path],
    allow_high_conflicts: bool = False,
    allow_regulator_changes: bool = False,
) -> dict:
    fdtoverlay = shutil.which("fdtoverlay")
    if not fdtoverlay:
        raise FileNotFoundError("fdtoverlay not found on PATH")

    conflicts = detect_overlay_conflicts(overlays)
    high_conflicts = [c for c in conflicts if c["severity"] == "HIGH"]
    if high_conflicts and not allow_high_conflicts:
        return {
            "ok": False,
            "stage": "conflict_check",
            "conflicts": conflicts,
            "errors": [f"Refusing to merge {len(high_conflicts)} HIGH-severity overlay conflict(s); pass --allow-conflicts to override."],
        }

    base_bytes = base_dtb.read_bytes()
    with tempfile.TemporaryDirectory(prefix="sgl_compose_") as td:
        tdir = Path(td)
        dtbos: list[Path] = []
        overlay_manifest = []
        for idx, ov in enumerate(overlays):
            dtbo = tdir / f"{idx:02d}_{ov.stem}.dtbo"
            compile_dtso(ov, dtbo, inc_dirs)
            dtbos.append(dtbo)
            overlay_manifest.append({
                "order": idx,
                "source": str(ov.name),
                "source_sha256": sha256_bytes(ov.read_bytes()),
                "dtbo_sha256": sha256_bytes(dtbo.read_bytes()),
                "dtbo_bytes": dtbo.stat().st_size,
            })

        out_dtb.parent.mkdir(parents=True, exist_ok=True)
        cmd = [fdtoverlay, "-i", str(base_dtb), "-o", str(out_dtb), *[str(x) for x in dtbos]]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            return {
                "ok": False,
                "stage": "fdtoverlay",
                "conflicts": conflicts,
                "errors": [f"fdtoverlay failed: {r.stderr[-1000:]}"],
            }

    composed_bytes = out_dtb.read_bytes()
    audit = audit_composed_dtb(composed_bytes, base_bytes, allow_regulator_changes=allow_regulator_changes)
    return {
        "ok": audit["ok"],
        "stage": "complete",
        "base_dtb_sha256": sha256_bytes(base_bytes),
        "composed_dtb_sha256": sha256_bytes(composed_bytes),
        "composed_dtb_bytes": len(composed_bytes),
        "overlays": overlay_manifest,
        "conflicts": conflicts,
        "audit": audit,
        "errors": audit["errors"],
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base-dtb", type=Path, required=True, help="Compiled Mahua 83QR base DTB")
    ap.add_argument("--overlay", type=Path, action="append", default=[], help="Overlay .dtso (repeatable, applied in order)")
    ap.add_argument("--include", "-I", type=Path, action="append", default=[], help="DT include directory (repeatable)")
    ap.add_argument("--out", type=Path, required=True, help="Output Super-DTB path")
    ap.add_argument("--manifest", type=Path, help="Optional JSON build manifest output path")
    ap.add_argument("--allow-conflicts", action="store_true", help="Proceed despite HIGH-severity cross-overlay conflicts")
    ap.add_argument("--allow-regulator-changes", action="store_true", help="Acknowledge intentional PMIC regulator voltage edits (warn instead of fail)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    res = compose(
        args.base_dtb,
        args.overlay,
        args.out,
        args.include,
        allow_high_conflicts=args.allow_conflicts,
        allow_regulator_changes=args.allow_regulator_changes,
    )
    if args.manifest:
        args.manifest.parent.mkdir(parents=True, exist_ok=True)
        args.manifest.write_text(json.dumps(res, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print("STATUS:", "PASS" if res["ok"] else "FAIL", f"(stage={res['stage']})")
        if res.get("composed_dtb_sha256"):
            print(f"  Super-DTB: {args.out} ({res['composed_dtb_bytes']} B, sha256={res['composed_dtb_sha256'][:16]}...)")
        print(f"  Overlays:  {len(args.overlay)} | Conflicts: {len(res.get('conflicts', []))}")
        if "audit" in res:
            a = res["audit"]
            print(f"  Audit:     +{len(a['added_nodes'])} nodes, {len(a['changed_properties'])} prop changes, "
                  f"{a['reserved_memory_regions_verified']} reserved-memory intervals, "
                  f"{a['thermal_critical_trips_verified']} critical thermal trips verified")
        for c in res.get("conflicts", []):
            print(f"  CONFLICT [{c['severity']}]: {c['target']} :: {c['property']} -> {c['writers']}")
        for w in res.get("audit", {}).get("warnings", []):
            print("  WARN:", w)
        for e in res.get("errors", []):
            print("  ERROR:", e)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
