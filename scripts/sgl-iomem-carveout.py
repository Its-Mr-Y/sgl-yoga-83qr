#!/usr/bin/env python3
"""
Validate a candidate reserved-memory carveout (e.g. ramoops black-box buffer)
against BOTH the compiled Mahua DTB's /reserved-memory intervals AND an
optional physical Linux `/proc/iomem` capture from the Yoga 83QR.

Zero external dependencies. Read-only unless `--write-overlay` is explicitly passed.
"""
from __future__ import annotations

import argparse
import json
import re
import runpy
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
AUDIT_V12 = HERE / "audit-v12.py"

IOMEM_RE = re.compile(r"^\s*([0-9a-fA-F]+)-([0-9a-fA-F]+)\s*:\s*(.+?)\s*$")


def parse_reserved_memory_from_dtb(dtb_bytes: bytes) -> list[dict]:
    """Extract all static [start, end) ranges from /reserved-memory in a DTB."""
    mod = runpy.run_path(str(AUDIT_V12))
    props = mod["nodes"](dtb_bytes)
    rm = props.get("/reserved-memory", {})
    addr_cells = struct.unpack(">I", rm["#address-cells"])[0] if "#address-cells" in rm else 2
    size_cells = struct.unpack(">I", rm["#size-cells"])[0] if "#size-cells" in rm else 2
    stride = (addr_cells + size_cells) * 4

    regions: list[dict] = []
    for path, node in sorted(props.items()):
        if not path.startswith("/reserved-memory/") or path.count("/") != 2:
            continue
        reg = node.get("reg")
        if not reg or len(reg) < stride or len(reg) % stride != 0:
            continue
        for off in range(0, len(reg), stride):
            base = int.from_bytes(reg[off : off + addr_cells * 4], "big")
            size = int.from_bytes(reg[off + addr_cells * 4 : off + stride], "big")
            regions.append({
                "source": "dtb",
                "name": path.split("/")[-1],
                "path": path,
                "start": base,
                "end": base + size,
                "size": size,
            })
    regions.sort(key=lambda r: (r["start"], r["end"]))
    return regions


def find_reserved_memory_overlaps(regions: list[dict]) -> list[dict]:
    """Return every pair of overlapping [start, end) reserved-memory regions."""
    ordered = sorted(regions, key=lambda r: (r["start"], r["end"]))
    overlaps: list[dict] = []
    for i in range(len(ordered)):
        a = ordered[i]
        for j in range(i + 1, len(ordered)):
            b = ordered[j]
            if b["start"] >= a["end"]:
                break
            overlaps.append({
                "a": a["name"],
                "a_range": [hex(a["start"]), hex(a["end"])],
                "b": b["name"],
                "b_range": [hex(b["start"]), hex(b["end"])],
                "overlap_bytes": min(a["end"], b["end"]) - max(a["start"], b["start"]),
            })
    return overlaps


def parse_proc_iomem(text: str) -> tuple[list[dict], list[dict]]:
    """
    Parse Linux `/proc/iomem` into:
      - system_ram: top-level `System RAM` ranges [start, end)
      - reserved: all non-free sub-entries and Reserved/ACPI/UEFI/Kernel ranges
    """
    system_ram: list[dict] = []
    reserved: list[dict] = []
    for raw in text.splitlines():
        m = IOMEM_RE.match(raw)
        if not m:
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        start = int(m.group(1), 16)
        end_incl = int(m.group(2), 16)
        end = end_incl + 1
        label = m.group(3)
        entry = {"source": "iomem", "name": label, "start": start, "end": end, "size": end - start, "indent": indent}
        if indent == 0 and label == "System RAM":
            system_ram.append(entry)
        else:
            reserved.append(entry)
    return system_ram, reserved


def validate_carveout(
    base: int,
    size: int,
    dtb_regions: list[dict],
    iomem_text: str | None = None,
    alignment: int = 0x100000,
) -> dict:
    """Validate [base, base + size) for alignment, DTB overlap, and /proc/iomem fit."""
    errors: list[str] = []
    warnings: list[str] = []
    end = base + size

    if size <= 0 or (size & (size - 1)) != 0:
        warnings.append(f"Size {hex(size)} is not a power of two (ramoops prefers power-of-two sizes).")
    if base % alignment != 0:
        errors.append(f"Base {hex(base)} is not aligned to {hex(alignment)}.")

    # Check existing DTB reserved-memory internal consistency + candidate overlap
    internal_overlaps = find_reserved_memory_overlaps(dtb_regions)
    if internal_overlaps:
        errors.append(f"Existing DTB /reserved-memory has internal overlaps: {internal_overlaps}")

    cand = {"source": "candidate", "name": "sgl_blackbox_ramoops", "start": base, "end": end, "size": size}
    cand_overlaps = [
        r for r in dtb_regions
        if not (end <= r["start"] or base >= r["end"])
    ]
    for r in cand_overlaps:
        errors.append(
            f"Candidate {hex(base)}..{hex(end)} overlaps DTB /reserved-memory/{r['name']} "
            f"({hex(r['start'])}..{hex(r['end'])})"
        )

    iomem_checked = False
    if iomem_text is not None:
        iomem_checked = True
        sys_ram, res_entries = parse_proc_iomem(iomem_text)
        inside_ram = any(r["start"] <= base and end <= r["end"] for r in sys_ram)
        if not inside_ram:
            errors.append(f"Candidate {hex(base)}..{hex(end)} does not lie cleanly within any top-level System RAM range.")
        for r in res_entries:
            if not (end <= r["start"] or base >= r["end"]):
                errors.append(
                    f"Candidate {hex(base)}..{hex(end)} overlaps /proc/iomem '{r['name']}' "
                    f"({hex(r['start'])}..{hex(r['end'])})"
                )
    else:
        warnings.append("No physical /proc/iomem supplied; verified against DTB /reserved-memory only.")

    return {
        "ok": len(errors) == 0,
        "candidate": {"base": hex(base), "end": hex(end), "size": hex(size)},
        "dtb_regions_checked": len(dtb_regions),
        "iomem_checked": iomem_checked,
        "errors": errors,
        "warnings": warnings,
    }


def suggest_safe_base(
    size: int,
    dtb_regions: list[dict],
    iomem_text: str,
    alignment: int = 0x400000,
    min_addr: int = 0x94000000,
) -> int | None:
    """Find the lowest aligned free [addr, addr + size) window inside System RAM."""
    sys_ram, res_entries = parse_proc_iomem(iomem_text)
    blocked = [(r["start"], r["end"]) for r in dtb_regions] + [(r["start"], r["end"]) for r in res_entries]
    blocked.sort()
    for ram in sorted(sys_ram, key=lambda x: x["start"]):
        cursor = max(ram["start"], min_addr)
        cursor = (cursor + alignment - 1) & ~(alignment - 1)
        while cursor + size <= ram["end"]:
            hit = None
            for bs, be in blocked:
                if not (cursor + size <= bs or cursor >= be):
                    hit = be
                    break
            if hit is None:
                return cursor
            cursor = (hit + alignment - 1) & ~(alignment - 1)
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dtb", type=Path, help="Compiled Mahua DTB to inspect for /reserved-memory")
    ap.add_argument("--iomem", type=Path, help="Physical /proc/iomem capture from Yoga 83QR")
    ap.add_argument("--base", type=lambda s: int(s, 0), default=0x94000000)
    ap.add_argument("--size", type=lambda s: int(s, 0), default=0x00400000)
    ap.add_argument("--suggest", action="store_true", help="Suggest lowest collision-free aligned base in /proc/iomem")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    dtb_regions = parse_reserved_memory_from_dtb(args.dtb.read_bytes()) if args.dtb else []
    iomem_text = args.iomem.read_text(encoding="utf-8") if args.iomem else None

    if args.suggest:
        if iomem_text is None:
            print("ERROR: --suggest requires --iomem", file=sys.stderr)
            return 2
        suggested = suggest_safe_base(args.size, dtb_regions, iomem_text)
        out = {"suggested_base": hex(suggested) if suggested is not None else None, "size": hex(args.size)}
        print(json.dumps(out, indent=2) if args.json else f"Suggested base: {out['suggested_base']} (size {out['size']})")
        return 0 if suggested is not None else 1

    res = validate_carveout(args.base, args.size, dtb_regions, iomem_text)
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print("STATUS:", "PASS" if res["ok"] else "FAIL")
        print(f"  Candidate: {res['candidate']['base']}..{res['candidate']['end']} ({res['candidate']['size']})")
        print(f"  Checked:   {res['dtb_regions_checked']} DTB reserved-memory nodes | iomem={res['iomem_checked']}")
        for w in res["warnings"]:
            print("  WARN:", w)
        for e in res["errors"]:
            print("  ERROR:", e)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
