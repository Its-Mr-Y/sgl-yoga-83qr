#!/usr/bin/env python3
"""Standalone pure-Python Mahua/Glymur FDT & DTS safety auditor.

Supports three composable execution modes with zero external Python dependencies:
1. static: Pure-Python DTS preprocessor/AST parser & safety auditor (no dtc needed).
2. fdt:    Pure-Python flattened device tree (.dtb/.dtbo) binary parser & verifier.
3. dtc:    Full cpp/gcc + dtc (+ optional fdtoverlay) pipeline feeding Mode 2.
4. sysfs:  Live or fixture /sys/firmware/devicetree/base directory tree auditor.

Also importable via `runpy.run_path` or `import` (compatible with `audit-v12.py`
and `tests/`).
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass, field
import hashlib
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
from typing import Any


BOARD_DTS_REL = "hardware/glymur-lenovo-yoga-slim7x.dts"
BOARD_DTS_SHA256 = "daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c"

BOARD_COMPAT_MAHUA = ("lenovo,yoga-slim7x-gen11", "qcom,mahua")
BOARD_COMPAT_GLYMUR = ("lenovo,yoga-slim7x-gen11", "qcom,glymur")

EXPECTED_GPIO_RESERVED = (4, 4, 10, 2, 44, 4, 65, 1)
RESERVED_GPIO_NUMS = frozenset({4, 5, 6, 7, 10, 11, 44, 45, 46, 47, 65})

MAHUA_CLUSTER0_MPIDRS = (0x0, 0x100, 0x200, 0x300, 0x400, 0x500)
MAHUA_CLUSTER1_MPIDRS = (0x10000, 0x10100, 0x10200, 0x10300, 0x10400, 0x10500)
MAHUA_CLUSTER2_MPIDRS = (0x20000, 0x20100, 0x20200, 0x20300, 0x20400, 0x20500)

THERMAL_CRIT_MAX_MC = 115000
THERMAL_CRIT_MIN_MC = 75000
REGULATOR_MAX_UV = 5500000
RPMH_REGULATOR_MAX_UV = 3600000

MAHUA_OMIT_LABELS = (
    "pmcx0102_d_e0",
    "pmcx0102_d0_thermal",
    "pmh0104_i_e0",
    "pmh0104_i0_thermal",
    "pmh0104_j_e0",
    "pmh0104_j0_thermal",
)

MAHUA_FORBIDDEN_PATHS = (
    "/cpus/cpu@20000",
    "/cpus/cpu@20100",
    "/cpus/cpu@20200",
    "/cpus/cpu@20300",
    "/cpus/cpu@20400",
    "/cpus/cpu@20500",
    "/cpus/cpu-map/cluster2",
    "/soc@0/pmu@100e400",
    "/soc@0/pcie@1c10000",
    "/soc@0/phy@f00000",
    "/soc@0/thermal-sensor@c232000",
    "/soc@0/thermal-sensor@c233000",
    "/soc@0/arbiter@c400000/spmi@c426000/pmic@3",
    "/soc@0/arbiter@c400000/spmi@c426000/pmic@8",
    "/soc@0/arbiter@c400000/spmi@c426000/pmic@9",
    "/thermal-zones/pmcx0102-d0-thermal",
    "/thermal-zones/pmh0104-i0-thermal",
    "/thermal-zones/pmh0104-j0-thermal",
    "/thermal-zones/aoss-6-thermal",
    "/thermal-zones/aoss-7-thermal",
    "/thermal-zones/ddr-2-thermal",
    "/thermal-zones/video-1-thermal",
)

MAHUA_FORBIDDEN_THERMAL_PREFIXES = (
    "/thermal-zones/cpu-2-",
    "/thermal-zones/cpullc-2-",
    "/thermal-zones/cpuillc-2-",
    "/thermal-zones/gpu-3-",
    "/thermal-zones/qmx-2-",
)

SPMI0_PATH = "/soc@0/arbiter@c400000/spmi@c426000"
TLMM_PATH = "/soc@0/pinctrl@f100000"
PCIE_PATHS = {
    "pcie4": "/soc@0/pcie@1bf0000",
    "pcie5": "/soc@0/pcie@1b40000",
    "pcie6": "/soc@0/pcie@1c00000",
}

FORBIDDEN_REPO_EXTS = frozenset({
    ".mbn", ".elf", ".fw", ".bin", ".tlv", ".b10f", ".b112", ".b201", ".b202",
    ".iso", ".img", ".qcow2", ".vdi", ".dtb", ".dtbo", ".pem", ".key",
})

FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9


@dataclass
class CheckResult:
    """Single audit check outcome."""

    check_id: str
    name: str
    status: str  # PASS, FAIL, WARN, SKIP
    severity: str  # CRITICAL, HIGH, INFO
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.check_id,
            "name": self.name,
            "status": self.status,
            "severity": self.severity,
            "message": self.message,
            "details": self.details,
        }


@dataclass
class TreeSnapshot:
    """Unified device tree representation shared across FDT, sysfs, and static DTS."""

    nodes: dict[str, dict[str, bytes]]
    source_kind: str
    source_path: str
    partial: bool = False
    labels: dict[str, str] = field(default_factory=dict)
    phandle_to_path: dict[int, str] = field(default_factory=dict)
    prop_label_refs: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    header: dict[str, int] = field(default_factory=dict)
    framing_errors: list[str] = field(default_factory=list)
    framing_warnings: list[str] = field(default_factory=list)
    unresolved_includes: list[str] = field(default_factory=list)
    deleted_nodes: list[str] = field(default_factory=list)
    raw_text: str = ""


# ---------------------------------------------------------------------------
# Pure-Python FDT Binary Parser
# ---------------------------------------------------------------------------

def _decode_str_list(raw: bytes) -> list[str]:
    if not raw:
        return []
    parts = raw.split(b"\x00")
    if parts and parts[-1] == b"":
        parts = parts[:-1]
    return [p.decode("utf-8", errors="replace") for p in parts]


def _decode_u32_list(raw: bytes) -> list[int]:
    if len(raw) % 4 != 0:
        raise ValueError(f"expected multiple of 4 bytes, got {len(raw)}")
    return list(struct.unpack(f">{len(raw) // 4}I", raw))


def _node_enabled(props: dict[str, bytes]) -> bool:
    status = props.get("status", b"okay\x00")
    return status in (b"okay\x00", b"ok\x00")


def _status_text(props: dict[str, bytes]) -> str:
    raw = props.get("status")
    if raw is None:
        return "okay (implicit)"
    vals = _decode_str_list(raw)
    return vals[0] if vals else "<empty>"


def parse_fdt(data: bytes, source_path: str = "<memory>") -> TreeSnapshot:
    """Parse a flattened device tree (.dtb/.dtbo) strictly without libfdt."""
    errors: list[str] = []
    warnings: list[str] = []
    if len(data) < 40:
        raise ValueError(f"DTB too small ({len(data)} bytes < 40-byte FDT header)")

    (
        magic,
        totalsize,
        off_dt_struct,
        off_dt_strings,
        off_mem_rsvmap,
        version,
        last_comp_version,
        boot_cpuid_phys,
        size_dt_strings,
        size_dt_struct,
    ) = struct.unpack_from(">10I", data, 0)

    header = {
        "magic": magic,
        "totalsize": totalsize,
        "off_dt_struct": off_dt_struct,
        "off_dt_strings": off_dt_strings,
        "off_mem_rsvmap": off_mem_rsvmap,
        "version": version,
        "last_comp_version": last_comp_version,
        "boot_cpuid_phys": boot_cpuid_phys,
        "size_dt_strings": size_dt_strings,
        "size_dt_struct": size_dt_struct,
    }

    if magic != FDT_MAGIC:
        raise ValueError(f"bad FDT magic 0x{magic:08x} (expected 0x{FDT_MAGIC:08x})")
    if totalsize != len(data):
        raise ValueError(f"FDT totalsize {totalsize} != blob size {len(data)}")
    if version < 17:
        errors.append(f"FDT version {version} < 17")
    if last_comp_version > 16 or last_comp_version > version:
        errors.append(f"invalid last_comp_version {last_comp_version} (version {version})")
    if off_dt_struct < 40 or off_dt_struct % 4 != 0:
        errors.append(f"unaligned/invalid off_dt_struct {off_dt_struct}")
    if off_dt_strings < 40:
        errors.append(f"invalid off_dt_strings {off_dt_strings}")
    if off_mem_rsvmap < 40 or off_mem_rsvmap % 8 != 0:
        errors.append(f"unaligned/invalid off_mem_rsvmap {off_mem_rsvmap}")
    if off_dt_struct + size_dt_struct > totalsize:
        raise ValueError("dt_struct exceeds totalsize")
    if off_dt_strings + size_dt_strings > totalsize:
        raise ValueError("dt_strings exceeds totalsize")
    if size_dt_struct < 4:
        raise ValueError("size_dt_struct too small")

    struct_end = off_dt_struct + size_dt_struct
    strings_end = off_dt_strings + size_dt_strings

    # Check non-overlap between dt_struct and dt_strings
    if not (struct_end <= off_dt_strings or strings_end <= off_dt_struct):
        errors.append("dt_struct and dt_strings regions overlap")

    # Validate mem_rsvmap termination and bounds
    rsv_pos = off_mem_rsvmap
    rsv_terminated = False
    while rsv_pos + 16 <= totalsize:
        addr, rsize = struct.unpack_from(">2Q", data, rsv_pos)
        rsv_pos += 16
        if addr == 0 and rsize == 0:
            rsv_terminated = True
            break
    if not rsv_terminated:
        errors.append("mem_rsvmap missing (0, 0) terminator within bounds")
    elif not (rsv_pos <= off_dt_struct or off_mem_rsvmap >= struct_end):
        errors.append("mem_rsvmap overlaps dt_struct")

    props: dict[str, dict[str, bytes]] = {}
    phandle_to_path: dict[int, str] = {}
    node_phandles: dict[str, tuple[int | None, int | None]] = {}
    stack: list[str] = []
    saw_root = False
    saw_root_end = False
    pos = off_dt_struct
    saw_end = False

    while pos + 4 <= struct_end:
        (token,) = struct.unpack_from(">I", data, pos)
        pos += 4
        if token == FDT_BEGIN_NODE:
            if saw_root_end:
                raise ValueError("FDT_BEGIN_NODE after root node closed")
            try:
                stop = data.index(b"\x00", pos, struct_end)
            except ValueError as exc:
                raise ValueError("unterminated FDT node name") from exc
            raw_name = data[pos:stop]
            try:
                node_name = raw_name.decode("ascii")
            except UnicodeDecodeError as exc:
                raise ValueError(f"non-ASCII node name {raw_name!r}") from exc
            if not stack:
                if node_name != "":
                    errors.append(f"root node name must be empty, got {node_name!r}")
                saw_root = True
            elif not node_name:
                errors.append("non-root node has empty name")
            stack.append(node_name)
            path = "/".join(stack) or "/"
            if path in props:
                raise ValueError(f"duplicate FDT node {path}")
            props[path] = {}
            pos = (stop + 4) & ~3
        elif token == FDT_END_NODE:
            if not stack:
                raise ValueError("unbalanced FDT_END_NODE")
            stack.pop()
            if not stack:
                saw_root_end = True
        elif token == FDT_PROP:
            if not stack:
                raise ValueError("FDT_PROP outside any node")
            if pos + 8 > struct_end:
                raise ValueError("truncated FDT_PROP header")
            length, nameoff = struct.unpack_from(">II", data, pos)
            pos += 8
            if nameoff >= size_dt_strings:
                raise ValueError(f"FDT_PROP string offset {nameoff} >= size_dt_strings {size_dt_strings}")
            try:
                str_stop = data.index(b"\x00", off_dt_strings + nameoff, strings_end)
            except ValueError as exc:
                raise ValueError("unterminated property name in dt_strings") from exc
            key = data[off_dt_strings + nameoff:str_stop].decode("ascii", errors="strict")
            if not key:
                errors.append("empty FDT property name")
            if pos + length > struct_end:
                raise ValueError(f"FDT_PROP {key!r} payload exceeds dt_struct")
            path = "/".join(stack) or "/"
            if key in props[path]:
                raise ValueError(f"duplicate DTB property {path}/{key}")
            val = data[pos:pos + length]
            props[path][key] = val
            if key in ("phandle", "linux,phandle"):
                if len(val) != 4:
                    errors.append(f"invalid {key} length {len(val)} at {path}")
                else:
                    ph = struct.unpack(">I", val)[0]
                    if ph == 0 or ph == 0xFFFFFFFF:
                        errors.append(f"illegal {key} value 0x{ph:x} at {path}")
                    prev = node_phandles.get(path, (None, None))
                    if key == "phandle":
                        node_phandles[path] = (ph, prev[1])
                    else:
                        node_phandles[path] = (prev[0], ph)
                    existing = phandle_to_path.get(ph)
                    if existing is not None and existing != path:
                        errors.append(f"duplicate phandle 0x{ph:x} on {existing} and {path}")
                    else:
                        phandle_to_path[ph] = path
            pos = (pos + length + 3) & ~3
        elif token == FDT_NOP:
            continue
        elif token == FDT_END:
            if stack:
                raise ValueError(f"FDT_END with unclosed nodes: {stack}")
            if not saw_root:
                raise ValueError("FDT_END with no root node")
            saw_end = True
            break
        else:
            raise ValueError(f"unknown FDT token {token} at offset {pos - 4}")

    if not saw_end:
        raise ValueError("missing FDT_END token")

    for path, (ph, lph) in node_phandles.items():
        if ph is not None and lph is not None and ph != lph:
            errors.append(f"mismatched phandle (0x{ph:x}) vs linux,phandle (0x{lph:x}) at {path}")

    labels: dict[str, str] = {}
    if "/__symbols__" in props:
        for sym, raw_target in props["/__symbols__"].items():
            targets = _decode_str_list(raw_target)
            if targets:
                labels[sym] = targets[0]

    return TreeSnapshot(
        nodes=props,
        source_kind="fdt",
        source_path=source_path,
        partial=False,
        labels=labels,
        phandle_to_path=phandle_to_path,
        header=header,
        framing_errors=errors,
        framing_warnings=warnings,
    )


def nodes(data: bytes, locations: dict[tuple[str, str], int] | None = None) -> dict[str, dict[str, bytes]]:
    """Compatibility helper matching scripts/audit-v12.py::nodes()."""
    snap = parse_fdt(data)
    if snap.framing_errors:
        raise ValueError("; ".join(snap.framing_errors))
    if locations is not None:
        # Populate property payload offsets for callers needing in-place patching offsets
        _, _, pos, strings, _, _, _, _, slen, nlen = struct.unpack_from(">10I", data)
        end = pos + nlen
        stack: list[str] = []
        while pos + 4 <= end:
            (token,) = struct.unpack_from(">I", data, pos)
            pos += 4
            if token == FDT_BEGIN_NODE:
                stop = data.index(b"\x00", pos, end)
                stack.append(data[pos:stop].decode("ascii"))
                pos = (stop + 4) & ~3
            elif token == FDT_END_NODE:
                stack.pop()
            elif token == FDT_PROP:
                length, offset = struct.unpack_from(">II", data, pos)
                pos += 8
                key = data[strings + offset:data.index(b"\x00", strings + offset, strings + slen)].decode("ascii")
                path = "/".join(stack) or "/"
                locations[path, key] = pos
                pos = (pos + length + 3) & ~3
            elif token == FDT_END:
                break
    return snap.nodes


# ---------------------------------------------------------------------------
# Sysfs Device Tree Loader
# ---------------------------------------------------------------------------

def load_sysfs_dt(base_dir: Path) -> TreeSnapshot:
    """Load /sys/firmware/devicetree/base (or synthetic sysfs fixture) into TreeSnapshot."""
    if not base_dir.is_dir():
        raise ValueError(f"sysfs device tree directory not found: {base_dir}")

    props: dict[str, dict[str, bytes]] = {}
    phandle_to_path: dict[int, str] = {}
    errors: list[str] = []

    for cur, _dirs, files in os.walk(base_dir):
        cur_path = Path(cur)
        rel = cur_path.relative_to(base_dir)
        dt_path = "/" if rel == Path(".") else "/" + rel.as_posix()
        node_props: dict[str, bytes] = {}
        for fname in sorted(files):
            fpath = cur_path / fname
            if fpath.is_file():
                val = fpath.read_bytes()
                node_props[fname] = val
                if fname == "phandle" and len(val) == 4:
                    ph = struct.unpack(">I", val)[0]
                    if ph in phandle_to_path and phandle_to_path[ph] != dt_path:
                        errors.append(f"duplicate phandle 0x{ph:x} in sysfs: {phandle_to_path[ph]} and {dt_path}")
                    elif ph != 0:
                        phandle_to_path[ph] = dt_path
        props[dt_path] = node_props

    if "/" not in props:
        raise ValueError(f"sysfs root missing in {base_dir}")

    return TreeSnapshot(
        nodes=props,
        source_kind="sysfs",
        source_path=str(base_dir),
        partial=False,
        phandle_to_path=phandle_to_path,
        framing_errors=errors,
    )


# ---------------------------------------------------------------------------
# Pure-Python Static DTS Preprocessor & AST Parser
# ---------------------------------------------------------------------------

_COMMENT_OR_STR_RE = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*[\s\S]*?\*/')


def _strip_comments(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        tok = match.group(0)
        if tok.startswith('"'):
            return tok
        return "\n" * tok.count("\n")

    return _COMMENT_OR_STR_RE.sub(repl, text)


def _join_line_continuations(text: str) -> str:
    return text.replace("\\\r\n", "").replace("\\\n", "")


class _StaticPreprocessor:
    """Minimal pure-Python preprocessor for DTS #include and dt-bindings #define."""

    def __init__(self, include_dirs: list[Path]) -> None:
        self.include_dirs = include_dirs
        self.macros: dict[str, str] = {}
        self.func_macros: dict[str, tuple[list[str], str]] = {}
        self.included_headers: set[Path] = set()
        self.unresolved_includes: list[str] = []

    def _find_include(self, inc: str, quoted: bool, current_dir: Path) -> Path | None:
        candidates: list[Path] = []
        if quoted:
            candidates.append(current_dir / inc)
        for d in self.include_dirs:
            candidates.append(d / inc)
        for c in candidates:
            if c.is_file():
                return c.resolve()
        return None

    def _parse_header(self, path: Path) -> None:
        rpath = path.resolve()
        if rpath in self.included_headers:
            return
        self.included_headers.add(rpath)
        raw = _join_line_continuations(_strip_comments(rpath.read_text(encoding="utf-8", errors="replace")))
        cond_stack: list[bool] = []
        for line in raw.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith("#"):
                directive = s[1:].strip()
                if directive.startswith("ifndef "):
                    sym = directive[7:].strip().split()[0]
                    cond_stack.append(sym not in self.macros)
                    continue
                if directive.startswith("ifdef "):
                    sym = directive[6:].strip().split()[0]
                    cond_stack.append(sym in self.macros)
                    continue
                if directive.startswith("if "):
                    cond_stack.append(True)
                    continue
                if directive.startswith("else"):
                    if cond_stack:
                        cond_stack[-1] = not cond_stack[-1]
                    continue
                if directive.startswith("endif"):
                    if cond_stack:
                        cond_stack.pop()
                    continue
                if not all(cond_stack):
                    continue
                if directive.startswith("include"):
                    m = re.match(r'include\s+([<"])([^>"]+)[>"]', directive)
                    if m:
                        target = self._find_include(m.group(2), m.group(1) == '"', rpath.parent)
                        if target is not None:
                            self._parse_header(target)
                        else:
                            self.unresolved_includes.append(m.group(2))
                elif directive.startswith("define"):
                    rest = directive[6:].strip()
                    fm = re.match(r'^([A-Za-z_][A-Za-z0-9_]*)\(([^)]*)\)\s*(.*)$', rest)
                    if fm:
                        args = [a.strip() for a in fm.group(2).split(",") if a.strip()]
                        self.func_macros[fm.group(1)] = (args, fm.group(3).strip())
                    else:
                        om = re.match(r'^([A-Za-z_][A-Za-z0-9_]*)(?:\s+(.*))?$', rest)
                        if om:
                            self.macros[om.group(1)] = (om.group(2) or "1").strip()

    def load_dts(self, text: str, base_dir: Path) -> str:
        """Recursively expand DTS #include files and harvest #define macros from .h headers."""
        clean = _join_line_continuations(_strip_comments(text))
        out_lines: list[str] = []
        for line in clean.splitlines():
            s = line.strip()
            if s.startswith("#"):
                directive = s[1:].strip()
                m = re.match(r'include\s+([<"])([^>"]+)[>"]', directive)
                if m:
                    inc_name = m.group(2)
                    target = self._find_include(inc_name, m.group(1) == '"', base_dir)
                    if target is None:
                        self.unresolved_includes.append(inc_name)
                        continue
                    if target.suffix == ".h":
                        self._parse_header(target)
                    else:
                        out_lines.append(self.load_dts(target.read_text(encoding="utf-8", errors="replace"), target.parent))
                    continue
                if directive.startswith("define"):
                    rest = directive[6:].strip()
                    om = re.match(r'^([A-Za-z_][A-Za-z0-9_]*)(?:\s+(.*))?$', rest)
                    if om:
                        self.macros[om.group(1)] = (om.group(2) or "1").strip()
                continue
            out_lines.append(line)
        return "\n".join(out_lines)


def _eval_int_expr(expr: str, macros: dict[str, str], func_macros: dict[str, tuple[list[str], str]], depth: int = 0) -> int:
    """Safely evaluate a C integer constant expression (no eval)."""
    if depth > 16:
        return 0
    s = expr.strip()
    if not s:
        return 0

    # Expand object-like and simple function-like macros
    def repl_func(m: re.Match[str]) -> str:
        name = m.group(1)
        if name not in func_macros:
            return m.group(0)
        params, body = func_macros[name]
        raw_args = [a.strip() for a in m.group(2).split(",")] if m.group(2).strip() else []
        expanded = body
        for p, a in zip(params, raw_args):
            expanded = re.sub(rf"\b{re.escape(p)}\b", f"({a})", expanded)
        return f"({expanded})"

    if func_macros:
        s = re.sub(r"\b([A-Za-z_][A-Za-z0-9_]*)\(([^()]*)\)", repl_func, s)

    def repl_ident(m: re.Match[str]) -> str:
        name = m.group(0)
        if name in macros:
            return f"({macros[name]})"
        return "0"

    # Strip integer suffixes like UL, ULL, U, L
    s = re.sub(r"\b(0x[0-9a-fA-F]+|0b[01]+|\d+)[uUlL]+\b", r"\1", s)
    # Replace non-literal identifiers with macro value or 0
    toks = re.findall(r"0x[0-9a-fA-F]+|0b[01]+|\d+|<<|>>|[A-Za-z_][A-Za-z0-9_]*|[()+\-*/%&|^~]", s)
    if not toks:
        return 0

    pos = 0

    def peek() -> str | None:
        return toks[pos] if pos < len(toks) else None

    def consume() -> str:
        nonlocal pos
        t = toks[pos]
        pos += 1
        return t

    def parse_or() -> int:
        v = parse_xor()
        while peek() == "|":
            consume()
            v |= parse_xor()
        return v

    def parse_xor() -> int:
        v = parse_and()
        while peek() == "^":
            consume()
            v ^= parse_and()
        return v

    def parse_and() -> int:
        v = parse_shift()
        while peek() == "&":
            consume()
            v &= parse_shift()
        return v

    def parse_shift() -> int:
        v = parse_add()
        while peek() in ("<<", ">>"):
            op = consume()
            rhs = parse_add()
            v = (v << rhs) if op == "<<" else (v >> rhs)
        return v

    def parse_add() -> int:
        v = parse_mul()
        while peek() in ("+", "-"):
            op = consume()
            rhs = parse_mul()
            v = v + rhs if op == "+" else v - rhs
        return v

    def parse_mul() -> int:
        v = parse_unary()
        while peek() in ("*", "/", "%"):
            op = consume()
            rhs = parse_unary()
            if op == "*":
                v *= rhs
            elif op == "/":
                v = v // rhs if rhs else 0
            else:
                v = v % rhs if rhs else 0
        return v

    def parse_unary() -> int:
        t = peek()
        if t == "-":
            consume()
            return -parse_unary()
        if t == "+":
            consume()
            return parse_unary()
        if t == "~":
            consume()
            return ~parse_unary()
        return parse_primary()

    def parse_primary() -> int:
        t = peek()
        if t is None:
            return 0
        if t == "(":
            consume()
            v = parse_or()
            if peek() == ")":
                consume()
            return v
        consume()
        if t.startswith(("0x", "0X")):
            return int(t, 16)
        if t.startswith(("0b", "0B")):
            return int(t, 2)
        if t.isdigit():
            return int(t, 10)
        if t in macros:
            return _eval_int_expr(macros[t], macros, func_macros, depth + 1)
        return 0

    return parse_or()


_DTS_TOK_RE = re.compile(
    r'"(?:\\.|[^"\\])*"'
    r"|/dts-v1/"
    r"|/plugin/"
    r"|/delete-node/"
    r"|/delete-property/"
    r"|/omit-if-no-ref/"
    r"|/bits/"
    r"|&\{[^}]+\}"
    r"|&[A-Za-z_][A-Za-z0-9_]*"
    r"|\{[^{}]*\}"
    r"|[{}();=,:<>[\]]"
    r"|/(?!/)"
    r"|\S+"
)


def _tokenize_dts(text: str) -> list[str]:
    # Tokenize without matching `{...}` as a single token; match single chars for braces/angles/brackets
    tok_re = re.compile(
        r'"(?:\\.|[^"\\])*"'
        r"|/dts-v1/"
        r"|/plugin/"
        r"|/delete-node/"
        r"|/delete-property/"
        r"|/omit-if-no-ref/"
        r"|/bits/"
        r"|&\{[^}]+\}"
        r"|&[A-Za-z_][A-Za-z0-9_]*"
        r"|[{}();=,:<>[\]]"
        r"|/"
        r"|[^\s{}();=,:<>[\]\"/&]+"
    )
    return tok_re.findall(text)


def _unquote_dts_string(tok: str) -> str:
    body = tok[1:-1]
    return bytes(body, "utf-8").decode("unicode_escape", errors="replace")


def parse_dts_static(
    dts_text: str,
    source_path: str = "<dts>",
    include_dirs: list[Path] | None = None,
    base_dir: Path | None = None,
) -> TreeSnapshot:
    """Parse DTS source text (and resolvable #includes) into a TreeSnapshot."""
    inc_dirs = list(include_dirs or [])
    if base_dir is not None and base_dir not in inc_dirs:
        inc_dirs.insert(0, base_dir)

    pp = _StaticPreprocessor(inc_dirs)
    expanded = pp.load_dts(dts_text, base_dir or Path.cwd())
    tokens = _tokenize_dts(expanded)

    nodes_map: dict[str, dict[str, bytes]] = {"/": {}}
    labels: dict[str, str] = {}
    label_phandles: dict[str, int] = {}
    phandle_to_path: dict[int, str] = {}
    prop_label_refs: dict[tuple[str, str], list[str]] = {}
    deleted_nodes: list[str] = []
    next_phandle = 1

    def ensure_node(path: str) -> dict[str, bytes]:
        if path not in nodes_map:
            nodes_map[path] = {}
        return nodes_map[path]

    def get_or_alloc_phandle(label: str) -> int:
        nonlocal next_phandle
        if label in label_phandles:
            return label_phandles[label]
        ph = next_phandle
        next_phandle += 1
        label_phandles[label] = ph
        target_path = labels.get(label)
        if target_path is not None:
            ensure_node(target_path)["phandle"] = struct.pack(">I", ph)
            phandle_to_path[ph] = target_path
        return ph

    def register_label(label: str, path: str) -> None:
        labels[label] = path
        if label in label_phandles:
            ph = label_phandles[label]
            ensure_node(path)["phandle"] = struct.pack(">I", ph)
            phandle_to_path[ph] = path

    def delete_subtree(target_path: str) -> None:
        deleted_nodes.append(target_path)
        prefix = target_path + "/"
        to_del = [p for p in nodes_map if p == target_path or p.startswith(prefix)]
        for p in to_del:
            del nodes_map[p]
        for lbl, lpath in list(labels.items()):
            if lpath == target_path or lpath.startswith(prefix):
                del labels[lbl]
        for ph, ppath in list(phandle_to_path.items()):
            if ppath == target_path or ppath.startswith(prefix):
                del phandle_to_path[ph]

    def resolve_ref_path(ref_tok: str) -> str:
        if ref_tok.startswith("&{") and ref_tok.endswith("}"):
            p = ref_tok[2:-1]
            ensure_node(p)
            return p
        lbl = ref_tok[1:]
        if lbl in labels:
            return labels[lbl]
        # Partial DTS mode: preserve label overlay block under /__label_refs__/<label>
        synth = f"/__label_refs__/{lbl}"
        ensure_node(synth)
        register_label(lbl, synth)
        return synth

    n_tok = len(tokens)
    pos = 0

    def parse_cell_list(cur_path: str, prop_name: str, bits: int) -> bytes:
        nonlocal pos
        pos += 1  # skip '<'
        cell_tokens: list[str] = []
        depth_paren = 0
        while pos < n_tok:
            t = tokens[pos]
            if t == ">" and depth_paren == 0:
                pos += 1
                break
            if t == "(":
                depth_paren += 1
            elif t == ")" and depth_paren > 0:
                depth_paren -= 1
            cell_tokens.append(t)
            pos += 1

        # Group parenthesized expressions into single cell strings
        items: list[str] = []
        i = 0
        while i < len(cell_tokens):
            t = cell_tokens[i]
            if t == "(":
                buf = [t]
                d = 1
                i += 1
                while i < len(cell_tokens) and d > 0:
                    if cell_tokens[i] == "(":
                        d += 1
                    elif cell_tokens[i] == ")":
                        d -= 1
                    buf.append(cell_tokens[i])
                    i += 1
                items.append(" ".join(buf))
            else:
                items.append(t)
                i += 1

        out = bytearray()
        refs: list[str] = []
        fmt = ">Q" if bits == 64 else ">I"
        mask = 0xFFFFFFFFFFFFFFFF if bits == 64 else 0xFFFFFFFF
        for item in items:
            if item.startswith("&"):
                lbl = item[2:-1] if item.startswith("&{") else item[1:]
                refs.append(lbl)
                val = get_or_alloc_phandle(lbl)
            else:
                val = _eval_int_expr(item, pp.macros, pp.func_macros)
            out.extend(struct.pack(fmt, val & mask))
        if refs:
            prop_label_refs.setdefault((cur_path, prop_name), []).extend(refs)
        return bytes(out)

    def parse_byte_array() -> bytes:
        nonlocal pos
        pos += 1  # skip '['
        out = bytearray()
        while pos < n_tok:
            t = tokens[pos]
            pos += 1
            if t == "]":
                break
            if re.fullmatch(r"[0-9a-fA-F]{2}", t):
                out.append(int(t, 16))
        return bytes(out)

    def parse_prop_value(cur_path: str, prop_name: str) -> bytes:
        nonlocal pos
        chunks: list[bytes] = []
        while pos < n_tok and tokens[pos] != ";":
            bits = 32
            if tokens[pos] == "/bits/":
                pos += 1
                if pos < n_tok and tokens[pos].isdigit():
                    bits = int(tokens[pos])
                    pos += 1
            if pos >= n_tok:
                break
            t = tokens[pos]
            if t.startswith('"'):
                # Adjacent string literals concatenate into a single NUL-terminated string
                parts: list[str] = []
                while pos < n_tok and tokens[pos].startswith('"'):
                    parts.append(_unquote_dts_string(tokens[pos]))
                    pos += 1
                chunks.append("".join(parts).encode("utf-8") + b"\x00")
            elif t == "<":
                chunks.append(parse_cell_list(cur_path, prop_name, bits))
            elif t == "[":
                chunks.append(parse_byte_array())
            elif t.startswith("&"):
                lbl = t[2:-1] if t.startswith("&{") else t[1:]
                prop_label_refs.setdefault((cur_path, prop_name), []).append(lbl)
                target = labels.get(lbl, f"&{lbl}")
                chunks.append(target.encode("utf-8") + b"\x00")
                pos += 1
            elif t == ",":
                pos += 1
            else:
                pos += 1
        if pos < n_tok and tokens[pos] == ";":
            pos += 1
        return b"".join(chunks)

    def parse_node_body(cur_path: str) -> None:
        nonlocal pos
        ensure_node(cur_path)
        while pos < n_tok:
            t = tokens[pos]
            if t == "}":
                pos += 1
                if pos < n_tok and tokens[pos] == ";":
                    pos += 1
                return
            if t == "/delete-node/":
                pos += 1
                if pos < n_tok:
                    target = tokens[pos]
                    pos += 1
                    if target.startswith("&"):
                        lbl = target[2:-1] if target.startswith("&{") else target[1:]
                        if lbl in labels:
                            delete_subtree(labels[lbl])
                    else:
                        child = f"/{target}" if cur_path == "/" else f"{cur_path}/{target}"
                        delete_subtree(child)
                if pos < n_tok and tokens[pos] == ";":
                    pos += 1
                continue
            if t == "/delete-property/":
                pos += 1
                if pos < n_tok:
                    pname = tokens[pos]
                    pos += 1
                    nodes_map.get(cur_path, {}).pop(pname, None)
                    prop_label_refs.pop((cur_path, pname), None)
                if pos < n_tok and tokens[pos] == ";":
                    pos += 1
                continue
            if t == "/omit-if-no-ref/":
                pos += 1
                continue

            # Collect optional labels: lbl1: lbl2: node_or_prop
            pending_labels: list[str] = []
            while pos + 1 < n_tok and tokens[pos + 1] == ":":
                pending_labels.append(tokens[pos])
                pos += 2
            if pos >= n_tok:
                break

            name = tokens[pos]
            if pos + 1 < n_tok and tokens[pos + 1] == "{":
                pos += 2
                child_path = f"/{name}" if cur_path == "/" else f"{cur_path}/{name}"
                ensure_node(child_path)
                for lbl in pending_labels:
                    register_label(lbl, child_path)
                parse_node_body(child_path)
                continue

            # Property assignment or boolean property
            pos += 1
            if pos < n_tok and tokens[pos] == "=":
                pos += 1
                nodes_map[cur_path][name] = parse_prop_value(cur_path, name)
            elif pos < n_tok and tokens[pos] == ";":
                pos += 1
                nodes_map[cur_path][name] = b""
            else:
                # Skip unexpected token sequence up to ';'
                while pos < n_tok and tokens[pos] not in (";", "}"):
                    pos += 1
                if pos < n_tok and tokens[pos] == ";":
                    pos += 1

    while pos < n_tok:
        t = tokens[pos]
        if t in ("/dts-v1/", "/plugin/"):
            pos += 1
            if pos < n_tok and tokens[pos] == ";":
                pos += 1
            continue
        if t == "/delete-node/":
            pos += 1
            if pos < n_tok:
                target = tokens[pos]
                pos += 1
                if target.startswith("&"):
                    lbl = target[2:-1] if target.startswith("&{") else target[1:]
                    if lbl in labels:
                        delete_subtree(labels[lbl])
                else:
                    delete_subtree("/" + target.lstrip("/"))
            if pos < n_tok and tokens[pos] == ";":
                pos += 1
            continue
        if t == "/" and pos + 1 < n_tok and tokens[pos + 1] == "{":
            pos += 2
            parse_node_body("/")
            continue
        if t.startswith("&") and pos + 1 < n_tok and tokens[pos + 1] == "{":
            pos += 2
            target_path = resolve_ref_path(t)
            parse_node_body(target_path)
            continue
        # Handle top-level labeled root/nodes if any
        if pos + 1 < n_tok and tokens[pos + 1] == ":":
            lbl = t
            pos += 2
            if pos < n_tok and tokens[pos] == "/" and pos + 1 < n_tok and tokens[pos + 1] == "{":
                pos += 2
                register_label(lbl, "/")
                parse_node_body("/")
                continue
        pos += 1

    # Link any label phandles whose labels were defined after first reference
    for lbl, ph in label_phandles.items():
        if lbl in labels:
            target_path = labels[lbl]
            if target_path in nodes_map:
                nodes_map[target_path]["phandle"] = struct.pack(">I", ph)
                phandle_to_path[ph] = target_path

    # Remove empty placeholder root if nothing populated
    partial = bool(pp.unresolved_includes)
    return TreeSnapshot(
        nodes=nodes_map,
        source_kind="static-dts",
        source_path=source_path,
        partial=partial,
        labels=labels,
        phandle_to_path=phandle_to_path,
        prop_label_refs=prop_label_refs,
        unresolved_includes=sorted(set(pp.unresolved_includes)),
        deleted_nodes=deleted_nodes,
        raw_text=dts_text,
    )


# ---------------------------------------------------------------------------
# Safety Audit Engine
# ---------------------------------------------------------------------------

def _detect_profile(snap: TreeSnapshot, requested: str) -> str:
    if requested != "auto":
        return requested
    root = snap.nodes.get("/", {})
    compat = _decode_str_list(root.get("compatible", b""))
    if "qcom,mahua" in compat:
        return "mahua"
    if "qcom,glymur" in compat:
        return "glymur"
    return "mahua"


def _find_tlmm(snap: TreeSnapshot) -> tuple[str | None, dict[str, bytes] | None]:
    if TLMM_PATH in snap.nodes:
        return TLMM_PATH, snap.nodes[TLMM_PATH]
    lbl_path = snap.labels.get("tlmm")
    if lbl_path and lbl_path in snap.nodes:
        return lbl_path, snap.nodes[lbl_path]
    if "/__label_refs__/tlmm" in snap.nodes:
        return "/__label_refs__/tlmm", snap.nodes["/__label_refs__/tlmm"]
    return None, None


def _check_gpio_consumers_safe(snap: TreeSnapshot, tlmm_path: str | None) -> list[str]:
    """Ensure no enabled node claims reserved TLMM GPIOs (especially GPIO 65 EC reset)."""
    violations: list[str] = []
    tlmm_phandle = None
    if tlmm_path and tlmm_path in snap.nodes and "phandle" in snap.nodes[tlmm_path]:
        raw_ph = snap.nodes[tlmm_path]["phandle"]
        if len(raw_ph) == 4:
            tlmm_phandle = struct.unpack(">I", raw_ph)[0]

    def scan_pinctrl_state(consumer_path: str, pinctrl_node_path: str) -> None:
        prefix = pinctrl_node_path + "/"
        for npath, pnode in snap.nodes.items():
            if (npath == pinctrl_node_path or npath.startswith(prefix)) and "pins" in pnode:
                for pin in _decode_str_list(pnode["pins"]):
                    m = re.fullmatch(r"gpio(\d+)", pin)
                    if m and int(m.group(1)) in RESERVED_GPIO_NUMS:
                        violations.append(f"{consumer_path} uses pinctrl {npath} claiming reserved pin {pin}")

    for path, node in snap.nodes.items():
        if not _node_enabled(node):
            continue

        # Check pinctrl-* phandles used by enabled consumers
        for prop_name, raw in node.items():
            if re.fullmatch(r"pinctrl-\d+", prop_name) and len(raw) >= 4 and len(raw) % 4 == 0:
                for ph in _decode_u32_list(raw):
                    target = snap.phandle_to_path.get(ph)
                    if target and (tlmm_path is None or target.startswith(tlmm_path + "/")):
                        scan_pinctrl_state(path, target)

        # Check *-gpios / gpio / interrupts-extended referencing tlmm
        for prop_name, raw in node.items():
            if not (prop_name == "gpio" or prop_name == "gpios" or prop_name.endswith("-gpios") or prop_name == "interrupts-extended"):
                continue
            if len(raw) < 8 or len(raw) % 4 != 0:
                continue
            cells = _decode_u32_list(raw)
            refs = snap.prop_label_refs.get((path, prop_name), [])
            uses_tlmm = "tlmm" in refs or (tlmm_phandle is not None and tlmm_phandle in cells)
            if not uses_tlmm:
                continue
            idx = 0
            while idx + 2 < len(cells):
                if (tlmm_phandle is not None and cells[idx] == tlmm_phandle) or (snap.source_kind == "static-dts" and "tlmm" in refs and idx == 0):
                    gpio_num = cells[idx + 1]
                    if gpio_num in RESERVED_GPIO_NUMS:
                        violations.append(f"{path}/{prop_name} references reserved TLMM GPIO {gpio_num}")
                    idx += 3
                else:
                    idx += 1
    return violations


def audit_tree(
    snap: TreeSnapshot,
    profile: str = "auto",
    expect_pcie4: str = "any",
    expect_pcie5: str = "any",
    expect_pcie6: str = "any",
    expect_pmic_b: str = "any",
    board_sha_result: CheckResult | None = None,
    repo_result: CheckResult | None = None,
) -> dict[str, Any]:
    """Run all device tree safety checks on a TreeSnapshot and return scorecard dict."""
    eff_profile = _detect_profile(snap, profile)
    checks: list[CheckResult] = []
    metrics: dict[str, Any] = {
        "nodes_count": len(snap.nodes),
        "cpu_count": 0,
        "clusters": [],
        "gpio_reserved_ranges": [],
        "shared_address_groups": 0,
        "thermal_critical_zones": 0,
        "max_critical_temp_mc": None,
        "regulators_checked": 0,
        "pmic_glink_endpoints": 0,
    }

    # SGL-DT-001: Board DTS SHA-256 Pin (if supplied or board source)
    if board_sha_result is not None:
        checks.append(board_sha_result)

    # SGL-DT-002: Binary FDT / Tree Structure
    if snap.source_kind in ("fdt", "dtc"):
        if snap.framing_errors:
            checks.append(CheckResult(
                "SGL-DT-002", "FDT Binary Framing & Structure", "FAIL", "CRITICAL",
                "; ".join(snap.framing_errors),
                {"header": snap.header},
            ))
        else:
            checks.append(CheckResult(
                "SGL-DT-002", "FDT Binary Framing & Structure", "PASS", "CRITICAL",
                f"Valid FDT v{snap.header.get('version')} ({snap.header.get('totalsize')} bytes, {len(snap.nodes)} nodes, {len(snap.phandle_to_path)} phandles)",
                {"header": snap.header},
            ))
    elif snap.source_kind == "static-dts":
        if snap.framing_errors:
            checks.append(CheckResult(
                "SGL-DT-002", "Static DTS Parse & Structure", "FAIL", "CRITICAL",
                "; ".join(snap.framing_errors),
            ))
        else:
            mode_note = "partial board-only AST (external .dtsi not in include path)" if snap.partial else "full include-resolved DTS AST"
            checks.append(CheckResult(
                "SGL-DT-002", "Static DTS Parse & Structure", "PASS", "CRITICAL",
                f"Parsed {mode_note} ({len(snap.nodes)} nodes, {len(snap.labels)} labels)",
                {"partial": snap.partial, "unresolved_includes": snap.unresolved_includes},
            ))
    else:
        checks.append(CheckResult(
            "SGL-DT-002", "Sysfs Tree Structure", "FAIL" if snap.framing_errors else "PASS", "CRITICAL",
            "; ".join(snap.framing_errors) if snap.framing_errors else f"Loaded sysfs device tree ({len(snap.nodes)} nodes)",
        ))

    # SGL-DT-003: Board & SoC Identity
    root = snap.nodes.get("/", {})
    compat = _decode_str_list(root.get("compatible", b""))
    expected_compat = list(BOARD_COMPAT_MAHUA if eff_profile == "mahua" else BOARD_COMPAT_GLYMUR)
    if compat == expected_compat:
        checks.append(CheckResult(
            "SGL-DT-003", "Board & SoC Identity", "PASS", "CRITICAL",
            f"Root compatible matches {eff_profile}: {compat}",
            {"compatible": compat},
        ))
    else:
        checks.append(CheckResult(
            "SGL-DT-003", "Board & SoC Identity", "FAIL", "CRITICAL",
            f"Expected compatible {expected_compat}, got {compat}",
            {"compatible": compat, "expected": expected_compat},
        ))

    # SGL-DT-004: CPU Topology & cpu-map Integrity
    cpus = {p: n for p, n in snap.nodes.items() if p.startswith("/cpus/cpu@") and p.count("/") == 2}
    metrics["cpu_count"] = len(cpus)
    if eff_profile == "mahua":
        if snap.partial and not cpus:
            # Partial board-only DTS does not include glymur.dtsi /cpus; verify no phantom cpu@20xxx
            stray_c2 = [p for p in snap.nodes if "cpu@20" in p or "cluster2" in p]
            checks.append(CheckResult(
                "SGL-DT-004", "12-Core Mahua CPU Topology", "FAIL" if stray_c2 else "PASS", "CRITICAL",
                f"Stray cluster2 CPU nodes in partial DTS: {stray_c2}" if stray_c2 else "Partial board DTS has no cluster2 CPU nodes (full /cpus requires glymur/mahua.dtsi)",
                {"partial": True},
            ))
        else:
            cpu_errs: list[str] = []
            expected_cpus = {f"/cpus/cpu@{m:x}": (0 if m < 0x10000 else 1, m) for m in (*MAHUA_CLUSTER0_MPIDRS, *MAHUA_CLUSTER1_MPIDRS)}
            if set(cpus.keys()) != set(expected_cpus.keys()):
                cpu_errs.append(f"expected 12 Mahua CPU nodes, found {len(cpus)}: {sorted(cpus.keys())}")
            for cpath, (cluster_idx, mpidr) in expected_cpus.items():
                if cpath not in cpus:
                    continue
                cnode = cpus[cpath]
                exp_compat = "qcom,oryon-2-2" if cluster_idx == 0 else "qcom,oryon-2-1"
                exp_cap = 1024 if cluster_idx == 0 else 1372
                c_compat = _decode_str_list(cnode.get("compatible", b""))
                if exp_compat not in c_compat:
                    cpu_errs.append(f"{cpath} compatible {c_compat} missing {exp_compat}")
                if "capacity-dmips-mhz" in cnode and len(cnode["capacity-dmips-mhz"]) == 4:
                    cap = struct.unpack(">I", cnode["capacity-dmips-mhz"])[0]
                    if cap != exp_cap:
                        cpu_errs.append(f"{cpath} capacity-dmips-mhz={cap} != {exp_cap}")
                if "reg" in cnode and len(cnode["reg"]) in (4, 8):
                    reg_val = int.from_bytes(cnode["reg"], "big")
                    if reg_val != mpidr:
                        cpu_errs.append(f"{cpath} reg=0x{reg_val:x} != 0x{mpidr:x}")

            cmap_clusters = {p for p in snap.nodes if p.startswith("/cpus/cpu-map/cluster") and p.count("/") == 3}
            if cmap_clusters != {"/cpus/cpu-map/cluster0", "/cpus/cpu-map/cluster1"}:
                cpu_errs.append(f"cpu-map clusters {sorted(cmap_clusters)} != [cluster0, cluster1]")
            for cl in range(2):
                for core in range(6):
                    core_path = f"/cpus/cpu-map/cluster{cl}/core{core}"
                    if core_path not in snap.nodes:
                        cpu_errs.append(f"missing {core_path}")
                        continue
                    mpidr = (cl << 16) | (core << 8)
                    cpath = f"/cpus/cpu@{mpidr:x}"
                    ref_raw = snap.nodes[core_path].get("cpu", b"")
                    if len(ref_raw) != 4:
                        cpu_errs.append(f"{core_path}/cpu missing or invalid phandle")
                    elif cpath in cpus:
                        ref_ph = struct.unpack(">I", ref_raw)[0]
                        cpu_ph = struct.unpack(">I", cpus[cpath].get("phandle", b"\x00\x00\x00\x00"))[0]
                        if ref_ph != cpu_ph:
                            cpu_errs.append(f"{core_path} phandle 0x{ref_ph:x} != {cpath} phandle 0x{cpu_ph:x}")

            metrics["clusters"] = [
                sum(1 for m in MAHUA_CLUSTER0_MPIDRS if f"/cpus/cpu@{m:x}" in cpus),
                sum(1 for m in MAHUA_CLUSTER1_MPIDRS if f"/cpus/cpu@{m:x}" in cpus),
            ]
            checks.append(CheckResult(
                "SGL-DT-004", "12-Core Mahua CPU Topology", "FAIL" if cpu_errs else "PASS", "CRITICAL",
                "; ".join(cpu_errs) if cpu_errs else "Verified 12-core X2E-80-100 topology (cluster0 x6 oryon-2-2 + cluster1 x6 oryon-2-1) and cpu-map phandles",
                {"clusters": metrics["clusters"]},
            ))
    else:
        # Glymur profile (18 cores)
        if snap.partial and not cpus:
            checks.append(CheckResult(
                "SGL-DT-004", "18-Core Glymur CPU Topology", "SKIP", "CRITICAL",
                "Partial board DTS without glymur.dtsi; full CPU topology checked when included",
            ))
        else:
            expected_18 = {f"/cpus/cpu@{(c << 16) + (i << 8):x}" for c in range(3) for i in range(6)}
            ok18 = set(cpus.keys()) == expected_18
            metrics["clusters"] = [sum(1 for i in range(6) if f"/cpus/cpu@{(c << 16) + (i << 8):x}" in cpus) for c in range(3)]
            checks.append(CheckResult(
                "SGL-DT-004", "18-Core Glymur CPU Topology", "PASS" if ok18 else "FAIL", "CRITICAL",
                "Verified 18-core Glymur topology (3x6 clusters)" if ok18 else f"Expected 18 Glymur CPUs, found {len(cpus)}",
                {"clusters": metrics["clusters"]},
            ))

    # SGL-DT-005: Cluster2 Hardware, PMIC & Thermal Exclusion (Mahua)
    if eff_profile == "mahua":
        c2_hits: list[str] = []
        for fpath in MAHUA_FORBIDDEN_PATHS:
            if fpath in snap.nodes:
                c2_hits.append(fpath)
        for path in snap.nodes:
            if any(path.startswith(pref) for pref in MAHUA_FORBIDDEN_THERMAL_PREFIXES):
                c2_hits.append(path)
        # Also verify shared PMIC pmic@2 present if spmi_bus0 is in tree
        if SPMI0_PATH in snap.nodes and f"{SPMI0_PATH}/pmic@2" not in snap.nodes:
            c2_hits.append(f"missing shared PMIC {SPMI0_PATH}/pmic@2")
        checks.append(CheckResult(
            "SGL-DT-005", "Cluster2 PMIC/Thermal/PCIe Exclusion", "FAIL" if c2_hits else "PASS", "CRITICAL",
            f"Forbidden cluster2 artifacts present: {c2_hits}" if c2_hits else "All cluster2 CPUs, bwmon, pcie3a, tsens6/7, and phantom PMICs (pmic@3/8/9) excluded",
            {"forbidden_hits": c2_hits},
        ))
    else:
        checks.append(CheckResult(
            "SGL-DT-005", "Cluster2 PMIC/Thermal/PCIe Exclusion", "SKIP", "CRITICAL",
            "Skipped under glymur (18-core) profile",
        ))

    # SGL-DT-006: TLMM GPIO-65 EC Reset Lock & Reserved Ranges
    tlmm_path, tlmm_node = _find_tlmm(snap)
    gpio_errs: list[str] = []
    if tlmm_node is None or "gpio-reserved-ranges" not in tlmm_node:
        gpio_errs.append(f"missing {TLMM_PATH}/gpio-reserved-ranges")
    else:
        raw_gr = tlmm_node["gpio-reserved-ranges"]
        try:
            ranges = tuple(_decode_u32_list(raw_gr))
            metrics["gpio_reserved_ranges"] = list(ranges)
            if ranges != EXPECTED_GPIO_RESERVED:
                gpio_errs.append(f"gpio-reserved-ranges {ranges} != expected {EXPECTED_GPIO_RESERVED}")
        except ValueError as exc:
            gpio_errs.append(f"malformed gpio-reserved-ranges: {exc}")
    gpio_errs.extend(_check_gpio_consumers_safe(snap, tlmm_path))
    checks.append(CheckResult(
        "SGL-DT-006", "TLMM GPIO-65 EC Reset Lock", "FAIL" if gpio_errs else "PASS", "CRITICAL",
        "; ".join(gpio_errs) if gpio_errs else f"TLMM reserved ranges {list(EXPECTED_GPIO_RESERVED)} intact (GPIO-65 EC reset locked; zero reserved GPIO consumers)",
        {"gpio_reserved_ranges": metrics["gpio_reserved_ranges"]},
    ))

    # SGL-DT-007: Shared-Address Sibling Mutual Exclusion
    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for path, node in snap.nodes.items():
        if path.startswith("/__"):
            continue
        parent, _, child = path.rpartition("/")
        if "@" in child and ("reg" in node or snap.partial):
            groups[(parent, child.split("@")[-1])].append(path)
    shared_groups = [g for g in groups.values() if len(g) >= 2]
    metrics["shared_address_groups"] = len(shared_groups)
    dual_enabled: list[list[str]] = []
    for grp in shared_groups:
        enabled = [p for p in grp if _node_enabled(snap.nodes[p])]
        if len(enabled) > 1:
            dual_enabled.append(enabled)
    checks.append(CheckResult(
        "SGL-DT-007", "Shared-Address Mutual Exclusion", "FAIL" if dual_enabled else "PASS", "CRITICAL",
        f"Multiple enabled siblings at shared address: {dual_enabled}" if dual_enabled else f"Verified {len(shared_groups)} shared-address sibling groups, zero dual-enabled",
        {"shared_groups": len(shared_groups), "conflicts": dual_enabled},
    ))

    # SGL-DT-008: Thermal Critical Trip Ceilings (<= 115000 mC)
    therm_errs: list[str] = []
    crit_temps: list[int] = []
    zones_with_trips = {p.rsplit("/trips", 1)[0] for p in snap.nodes if "/thermal-zones/" in p and p.endswith("/trips")}
    zones_with_crit: set[str] = set()
    for path, node in snap.nodes.items():
        if "/thermal-zones/" not in path or "/trips/" not in path:
            continue
        ttype = _decode_str_list(node.get("type", b""))
        if "critical" in ttype:
            zone_path = path.split("/trips/", 1)[0]
            zones_with_crit.add(zone_path)
            raw_temp = node.get("temperature", b"")
            if len(raw_temp) != 4:
                therm_errs.append(f"missing/invalid critical trip temperature at {path}")
            else:
                temp_mc = struct.unpack(">I", raw_temp)[0]
                crit_temps.append(temp_mc)
                if temp_mc > THERMAL_CRIT_MAX_MC:
                    therm_errs.append(f"unsafe critical trip {temp_mc} mC > {THERMAL_CRIT_MAX_MC} mC at {path}")
                elif temp_mc < THERMAL_CRIT_MIN_MC:
                    therm_errs.append(f"suspiciously low critical trip {temp_mc} mC < {THERMAL_CRIT_MIN_MC} mC at {path}")
    for zpath in sorted(zones_with_trips - zones_with_crit):
        if _node_enabled(snap.nodes.get(zpath, {})):
            therm_errs.append(f"thermal zone {zpath} has trips without a critical trip")
    metrics["thermal_critical_zones"] = len(crit_temps)
    metrics["max_critical_temp_mc"] = max(crit_temps) if crit_temps else None
    if not crit_temps and snap.partial:
        checks.append(CheckResult(
            "SGL-DT-008", "Thermal Critical Trip Ceilings", "FAIL" if therm_errs else "PASS", "CRITICAL",
            "; ".join(therm_errs) if therm_errs else "No unsafe critical trips in board DTS (SoC/PMIC thermal zones reside in included .dtsi)",
        ))
    else:
        checks.append(CheckResult(
            "SGL-DT-008", "Thermal Critical Trip Ceilings", "FAIL" if therm_errs else "PASS", "CRITICAL",
            "; ".join(therm_errs) if therm_errs else f"Verified {len(crit_temps)} critical trips (max {max(crit_temps) if crit_temps else 0} mC <= {THERMAL_CRIT_MAX_MC} mC)",
            {"critical_count": len(crit_temps), "max_temp_mc": metrics["max_critical_temp_mc"]},
        ))

    # SGL-DT-009: Regulator min <= max & Voltage Safety Ceilings
    reg_errs: list[str] = []
    reg_warns: list[str] = []
    reg_count = 0
    for path, node in snap.nodes.items():
        has_min = "regulator-min-microvolt" in node
        has_max = "regulator-max-microvolt" in node
        if not (has_min or has_max):
            continue
        reg_count += 1
        lo = hi = None
        if has_min:
            if len(node["regulator-min-microvolt"]) != 4:
                reg_errs.append(f"invalid regulator-min-microvolt length at {path}")
            else:
                lo = struct.unpack(">I", node["regulator-min-microvolt"])[0]
        if has_max:
            if len(node["regulator-max-microvolt"]) != 4:
                reg_errs.append(f"invalid regulator-max-microvolt length at {path}")
            else:
                hi = struct.unpack(">I", node["regulator-max-microvolt"])[0]
        if lo is not None and (lo == 0 or lo > REGULATOR_MAX_UV):
            reg_errs.append(f"out-of-spec regulator-min-microvolt {lo} uV at {path}")
        if hi is not None and (hi == 0 or hi > REGULATOR_MAX_UV):
            reg_errs.append(f"out-of-spec regulator-max-microvolt {hi} uV at {path}")
        if lo is not None and hi is not None:
            if lo > hi:
                reg_errs.append(f"inverted regulator range {lo} > {hi} uV at {path}")
            compat = _decode_str_list(node.get("compatible", b""))
            if "regulator-fixed" in compat and lo != hi:
                reg_warns.append(f"fixed regulator {path} has min {lo} != max {hi}")
        rname = "".join(_decode_str_list(node.get("regulator-name", b"")))
        if (rname.startswith("vreg_l") or rname.startswith("vreg_s")) and hi is not None and hi > RPMH_REGULATOR_MAX_UV:
            reg_errs.append(f"RPMh regulator {rname} ({path}) exceeds {RPMH_REGULATOR_MAX_UV} uV: {hi} uV")
    metrics["regulators_checked"] = reg_count
    if reg_errs:
        checks.append(CheckResult(
            "SGL-DT-009", "Regulator Voltage Safety Bounds", "FAIL", "CRITICAL",
            "; ".join(reg_errs), {"regulators_checked": reg_count},
        ))
    elif reg_warns:
        checks.append(CheckResult(
            "SGL-DT-009", "Regulator Voltage Safety Bounds", "WARN", "HIGH",
            "; ".join(reg_warns), {"regulators_checked": reg_count},
        ))
    else:
        checks.append(CheckResult(
            "SGL-DT-009", "Regulator Voltage Safety Bounds", "PASS", "CRITICAL",
            f"Verified {reg_count} regulators (min <= max, within safe microvolt ceilings)",
            {"regulators_checked": reg_count},
        ))

    # SGL-DT-010: pmic-glink & remote-endpoint Graph Symmetry
    glink_errs: list[str] = []
    glink_eps = 0
    if "/pmic-glink" in snap.nodes:
        for cid in range(3):
            for pid in range(2):
                ep_path = f"/pmic-glink/connector@{cid}/ports/port@{pid}/endpoint"
                if ep_path not in snap.nodes:
                    glink_errs.append(f"missing pmic-glink endpoint {ep_path}")
                elif "remote-endpoint" not in snap.nodes[ep_path]:
                    glink_errs.append(f"missing remote-endpoint on {ep_path}")
                else:
                    glink_eps += 1

    # Verify symmetry for all remote-endpoint edges
    edges_checked = 0
    for ep_path, node in snap.nodes.items():
        if "remote-endpoint" not in node:
            continue
        raw_re = node["remote-endpoint"]
        if len(raw_re) != 4:
            glink_errs.append(f"invalid remote-endpoint property length at {ep_path}")
            continue
        target_ph = struct.unpack(">I", raw_re)[0]
        target_path = snap.phandle_to_path.get(target_ph)
        if target_path is None:
            # Check static label reference fallback if partial
            refs = snap.prop_label_refs.get((ep_path, "remote-endpoint"), [])
            if refs and snap.labels.get(refs[0]) in snap.nodes:
                target_path = snap.labels[refs[0]]
        if target_path is None or target_path not in snap.nodes:
            glink_errs.append(f"{ep_path} remote-endpoint target missing (phandle 0x{target_ph:x})")
            continue
        back_raw = snap.nodes[target_path].get("remote-endpoint")
        if not back_raw or len(back_raw) != 4:
            glink_errs.append(f"asymmetric remote-endpoint: {ep_path} -> {target_path}, but target lacks remote-endpoint")
            continue
        back_ph = struct.unpack(">I", back_raw)[0]
        back_path = snap.phandle_to_path.get(back_ph)
        if back_path != ep_path:
            glink_errs.append(f"asymmetric remote-endpoint: {ep_path} -> {target_path} -> {back_path}")
        edges_checked += 1
    metrics["pmic_glink_endpoints"] = glink_eps
    checks.append(CheckResult(
        "SGL-DT-010", "pmic-glink & Endpoint Graph Symmetry", "FAIL" if glink_errs else "PASS", "HIGH",
        "; ".join(glink_errs) if glink_errs else f"Verified {glink_eps} pmic-glink USB-C endpoints and {edges_checked} symmetric remote-endpoint links",
        {"pmic_glink_endpoints": glink_eps, "edges_checked": edges_checked},
    ))

    # SGL-DT-011: PCIe & PMIC Policy Expectations (if requested)
    policy_errs: list[str] = []
    policy_checked: list[str] = []
    for name, exp in (("pcie4", expect_pcie4), ("pcie5", expect_pcie5), ("pcie6", expect_pcie6)):
        if exp == "any":
            continue
        policy_checked.append(f"{name}={exp}")
        ppath = PCIE_PATHS[name]
        if ppath not in snap.nodes:
            lbl_path = snap.labels.get(name)
            ppath = lbl_path if lbl_path and lbl_path in snap.nodes else f"/__label_refs__/{name}"
        if ppath not in snap.nodes:
            policy_errs.append(f"{name} node absent (expected {exp})")
            continue
        is_on = _node_enabled(snap.nodes[ppath])
        if (exp == "on" and not is_on) or (exp == "off" and is_on):
            policy_errs.append(f"{name} status is {_status_text(snap.nodes[ppath])}, expected {exp}")

    if expect_pmic_b != "any":
        policy_checked.append(f"pmic-b={expect_pmic_b}")
        pmic_b_path = f"{SPMI0_PATH}/pmic@1"
        present = pmic_b_path in snap.nodes and _node_enabled(snap.nodes[pmic_b_path])
        if (expect_pmic_b == "on" and not present) or (expect_pmic_b == "off" and present):
            policy_errs.append(f"pmic@1 present/enabled={present}, expected {expect_pmic_b}")

    if policy_checked:
        checks.append(CheckResult(
            "SGL-DT-011", "PCIe & PMIC Policy Expectations", "FAIL" if policy_errs else "PASS", "HIGH",
            "; ".join(policy_errs) if policy_errs else f"Verified policy: {', '.join(policy_checked)}",
        ))

    if repo_result is not None:
        checks.append(repo_result)

    counts = {
        "total": len(checks),
        "passed": sum(1 for c in checks if c.status == "PASS"),
        "failed": sum(1 for c in checks if c.status == "FAIL"),
        "warned": sum(1 for c in checks if c.status == "WARN"),
        "skipped": sum(1 for c in checks if c.status == "SKIP"),
    }
    return {
        "tool": "sgl-dt-audit",
        "version": "1.0",
        "mode": snap.source_kind,
        "profile": eff_profile,
        "target": snap.source_path,
        "partial": snap.partial,
        "ok": counts["failed"] == 0,
        "summary": counts,
        "metrics": metrics,
        "checks": [c.to_dict() for c in checks],
    }


# ---------------------------------------------------------------------------
# Repo & Toolchain Orchestration
# ---------------------------------------------------------------------------

def check_board_sha(board_path: Path, allow_modified: bool = False) -> CheckResult:
    """Verify hardware/glymur-lenovo-yoga-slim7x.dts matches pinned Linux v7.4 SHA-256."""
    if not board_path.is_file():
        return CheckResult(
            "SGL-DT-001", "Board DTS SHA-256 Pin", "FAIL", "CRITICAL",
            f"Missing board DTS: {board_path}",
        )
    digest = hashlib.sha256(board_path.read_bytes()).hexdigest()
    if digest == BOARD_DTS_SHA256:
        return CheckResult(
            "SGL-DT-001", "Board DTS SHA-256 Pin", "PASS", "CRITICAL",
            f"Matches pinned Linux v7.4 SHA-256 ({digest[:16]}...)",
            {"sha256": digest},
        )
    status = "WARN" if allow_modified else "FAIL"
    return CheckResult(
        "SGL-DT-001", "Board DTS SHA-256 Pin", status, "CRITICAL",
        f"Board DTS SHA-256 {digest} != pinned {BOARD_DTS_SHA256}",
        {"sha256": digest, "expected": BOARD_DTS_SHA256},
    )


def check_repo_hygiene(repo_root: Path, include_dirs: list[Path], allow_modified: bool = False) -> tuple[CheckResult, dict[str, Any] | None]:
    """Validate scripts/mahua.py::adapt() in-memory and reject forbidden binaries in Git/hardware."""
    errs: list[str] = []
    board_path = repo_root / BOARD_DTS_REL
    mahua_path = repo_root / "scripts" / "mahua.py"
    adapted_scorecard: dict[str, Any] | None = None

    # 1. Verify zero proprietary firmware/binaries in git-tracked or hardware/ files
    git_dir = repo_root / ".git"
    tracked_files: list[str] = []
    if git_dir.exists() and shutil.which("git"):
        res = subprocess.run(["git", "-C", str(repo_root), "ls-files"], capture_output=True, text=True)
        if res.returncode == 0:
            tracked_files = res.stdout.splitlines()
    for rel in tracked_files:
        p = Path(rel)
        if p.suffix.lower() in FORBIDDEN_REPO_EXTS:
            errs.append(f"Forbidden binary/firmware tracked in Git: {rel}")

    hw_dir = repo_root / "hardware"
    if hw_dir.is_dir():
        for f in hw_dir.rglob("*"):
            if f.is_file() and f.suffix.lower() in FORBIDDEN_REPO_EXTS:
                errs.append(f"Forbidden binary file in hardware/: {f.relative_to(repo_root)}")

    # 2. Validate scripts/mahua.py::adapt() in-memory
    if not mahua_path.is_file():
        errs.append("Missing scripts/mahua.py")
    elif board_path.is_file():
        try:
            mod = runpy.run_path(str(mahua_path))
            adapted_text = mod["adapt"](board_path.read_text(encoding="utf-8"))
            for lbl in MAHUA_OMIT_LABELS:
                if f"/delete-node/ &{lbl};" not in adapted_text:
                    errs.append(f"mahua.adapt() missing /delete-node/ &{lbl};")
            if '#include "mahua.dtsi"' not in adapted_text:
                errs.append("mahua.adapt() missing #include \"mahua.dtsi\"")
            snap = parse_dts_static(
                adapted_text,
                source_path="scripts/mahua.py::adapt(glymur-lenovo-yoga-slim7x.dts)",
                include_dirs=[board_path.parent, *include_dirs],
                base_dir=board_path.parent,
            )
            adapted_scorecard = audit_tree(
                snap,
                profile="mahua",
                board_sha_result=check_board_sha(board_path, allow_modified=allow_modified),
            )
            if not adapted_scorecard["ok"]:
                failed_ids = [c["id"] for c in adapted_scorecard["checks"] if c["status"] == "FAIL"]
                errs.append(f"mahua.adapt() audit failed checks: {failed_ids}")
        except Exception as exc:
            errs.append(f"mahua.adapt() validation raised {exc}")

    res_check = CheckResult(
        "SGL-DT-012",
        "Repo Hygiene & Mahua Transform",
        "FAIL" if errs else "PASS",
        "CRITICAL",
        "; ".join(errs) if errs else "Zero forbidden binaries/firmware in Git; scripts/mahua.py::adapt() verified in-memory",
        {"tracked_files_scanned": len(tracked_files), "mahua_adapted_ok": bool(adapted_scorecard and adapted_scorecard["ok"])},
    )
    return res_check, adapted_scorecard


def compile_with_dtc(
    dts_path: Path,
    include_dirs: list[Path],
    overlays: list[Path] | None = None,
) -> tuple[bytes, list[str]]:
    """Preprocess DTS with cpp/gcc, compile with dtc, optionally apply overlays with fdtoverlay."""
    cpp_bin = shutil.which("cpp-13") or shutil.which("cpp") or shutil.which("gcc")
    dtc_bin = shutil.which("dtc")
    if not cpp_bin or not dtc_bin:
        raise RuntimeError("dtc mode requires both cpp/gcc and dtc in PATH")

    inc_args: list[str] = ["-I", str(dts_path.parent)]
    dtc_inc: list[str] = ["-i", str(dts_path.parent)]
    for d in include_dirs:
        inc_args.extend(["-I", str(d)])
        dtc_inc.extend(["-i", str(d)])

    warnings: list[str] = []
    with tempfile.TemporaryDirectory(prefix="sgl_dt_audit_") as tmp:
        tdir = Path(tmp)
        pp_path = tdir / "board.pp.dts"
        dtb_path = tdir / "board.dtb"

        cpp_cmd = [cpp_bin, "-nostdinc", *inc_args, "-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(dts_path), "-o", str(pp_path)]
        if Path(cpp_bin).name.startswith("gcc"):
            cpp_cmd.insert(1, "-E")
        r_cpp = subprocess.run(cpp_cmd, capture_output=True, text=True)
        if r_cpp.returncode != 0:
            raise RuntimeError(f"preprocessor failed: {r_cpp.stderr.strip()}")
        if r_cpp.stderr.strip():
            warnings.extend(r_cpp.stderr.strip().splitlines())

        dtc_cmd = [dtc_bin, "-I", "dts", "-O", "dtb", "-b", "0", "-W", "unique_unit_address_if_enabled"]
        if overlays:
            dtc_cmd.append("-@")
        dtc_cmd.extend([*dtc_inc, "-o", str(dtb_path), str(pp_path)])
        r_dtc = subprocess.run(dtc_cmd, capture_output=True, text=True)
        if r_dtc.returncode != 0:
            raise RuntimeError(f"dtc failed: {r_dtc.stderr.strip()}")
        if r_dtc.stderr.strip():
            warnings.extend(r_dtc.stderr.strip().splitlines())

        current_dtb = dtb_path
        if overlays:
            fdtov_bin = shutil.which("fdtoverlay")
            if not fdtov_bin:
                raise RuntimeError("fdtoverlay required when --overlay is specified")
            dtbo_paths: list[Path] = []
            for idx, ov in enumerate(overlays):
                if not ov.is_file():
                    raise RuntimeError(f"overlay file not found: {ov}")
                if ov.suffix == ".dtbo":
                    dtbo_paths.append(ov)
                else:
                    ov_pp = tdir / f"ov_{idx}.pp.dts"
                    ov_dtbo = tdir / f"ov_{idx}.dtbo"
                    ov_cpp = [cpp_bin, "-nostdinc", *inc_args, "-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(ov), "-o", str(ov_pp)]
                    if Path(cpp_bin).name.startswith("gcc"):
                        ov_cpp.insert(1, "-E")
                    r_ov_cpp = subprocess.run(ov_cpp, capture_output=True, text=True)
                    if r_ov_cpp.returncode != 0:
                        raise RuntimeError(f"overlay preprocessor failed ({ov}): {r_ov_cpp.stderr.strip()}")
                    if r_ov_cpp.stderr.strip():
                        warnings.extend(r_ov_cpp.stderr.strip().splitlines())
                    r_ov_dtc = subprocess.run(
                        [dtc_bin, "-I", "dts", "-O", "dtb", "-@", *dtc_inc, "-o", str(ov_dtbo), str(ov_pp)],
                        capture_output=True,
                        text=True,
                    )
                    if r_ov_dtc.returncode != 0:
                        raise RuntimeError(f"overlay dtc failed ({ov}): {r_ov_dtc.stderr.strip()}")
                    if r_ov_dtc.stderr.strip():
                        warnings.extend(r_ov_dtc.stderr.strip().splitlines())
                    dtbo_paths.append(ov_dtbo)
            merged = tdir / "merged.dtb"
            r_ov = subprocess.run([fdtov_bin, "-i", str(current_dtb), "-o", str(merged), *(str(p) for p in dtbo_paths)],
                                  capture_output=True, text=True)
            if r_ov.returncode != 0:
                raise RuntimeError(f"fdtoverlay failed: {r_ov.stderr.strip()}")
            current_dtb = merged

        return current_dtb.read_bytes(), warnings


# ---------------------------------------------------------------------------
# Output Formatting (Text / JSON / Markdown)
# ---------------------------------------------------------------------------

def format_json(scorecard: dict[str, Any]) -> str:
    return json.dumps(scorecard, indent=2) + "\n"


def format_markdown(scorecard: dict[str, Any]) -> str:
    s = scorecard["summary"]
    verdict = "PASS" if scorecard["ok"] else "FAIL"
    lines = [
        "# SGL Device Tree Safety Audit Scorecard",
        "",
        f"- **Verdict:** `{verdict}`",
        f"- **Mode:** `{scorecard['mode']}` (partial={scorecard['partial']})",
        f"- **Profile:** `{scorecard['profile']}`",
        f"- **Target:** `{scorecard['target']}`",
        f"- **Summary:** {s['passed']} passed, {s['failed']} failed, {s['warned']} warned, {s['skipped']} skipped ({s['total']} total)",
        "",
        "| ID | Check | Status | Severity | Details |",
        "| --- | --- | --- | --- | --- |",
    ]
    for chk in scorecard["checks"]:
        msg = chk["message"].replace("|", "\\|").replace("\n", " ")
        lines.append(f"| `{chk['id']}` | {chk['name']} | **{chk['status']}** | {chk['severity']} | {msg} |")
    lines.append("")
    return "\n".join(lines)


def format_text(scorecard: dict[str, Any], quiet: bool = False) -> str:
    s = scorecard["summary"]
    verdict = "PASS" if scorecard["ok"] else "FAIL"
    if quiet:
        return f"sgl-dt-audit: {verdict} ({s['passed']}/{s['total']} passed, {s['failed']} failed, {s['warned']} warned)\n"
    lines = [
        f"sgl-dt-audit [{scorecard['mode']} | {scorecard['profile']}] {scorecard['target']}: {verdict}",
    ]
    for chk in scorecard["checks"]:
        lines.append(f"  [{chk['status']:4s}] {chk['id']} {chk['name']}: {chk['message']}")
    lines.append(f"Summary: {s['passed']} passed, {s['failed']} failed, {s['warned']} warned, {s['skipped']} skipped")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Standalone Mahua/Glymur FDT & DTS safety auditor (zero external deps).",
    )
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--dtb", type=Path, help="Compiled .dtb/.dtbo file to audit in pure-Python FDT mode")
    src.add_argument("--dts", type=Path, help="DTS source file to audit (default: hardware/glymur-lenovo-yoga-slim7x.dts)")
    src.add_argument("--sysfs", nargs="?", const=Path("/sys/firmware/devicetree/base"), type=Path,
                     help="Live or fixture /sys/firmware/devicetree/base path")

    ap.add_argument("--mode", choices=("auto", "static", "fdt", "dtc", "sysfs"), default="auto",
                    help="Execution mode (default: auto)")
    ap.add_argument("--profile", choices=("auto", "mahua", "glymur"), default="auto",
                    help="Expected SoC topology profile (default: auto)")
    ap.add_argument("-I", "--include-dir", action="append", default=[], type=Path,
                    help="Additional DTS/header include directory (repeatable)")
    ap.add_argument("--overlay", action="append", default=[], type=Path,
                    help="DTSO/DTBO overlay to apply in dtc mode (repeatable)")
    ap.add_argument("--expect-pcie4", choices=("on", "off", "any"), default="any")
    ap.add_argument("--expect-pcie5", choices=("on", "off", "any"), default="any")
    ap.add_argument("--expect-pcie6", choices=("on", "off", "any"), default="any")
    ap.add_argument("--expect-pmic-b", choices=("on", "off", "any"), default="any")
    ap.add_argument("--check-repo", action="store_true",
                    help="Verify board DTS SHA-256, mahua.py::adapt(), and zero forbidden binaries in Git")
    ap.add_argument("--allow-modified-board", action="store_true",
                    help="Downgrade board DTS SHA-256 mismatch from FAIL to WARN")
    ap.add_argument("--strict", action="store_true",
                    help="Exit 1 if any check produces WARN as well as FAIL")
    ap.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    ap.add_argument("--json", action="store_true", help="Alias for --format json")
    ap.add_argument("--markdown", action="store_true", help="Alias for --format markdown")
    ap.add_argument("--out", type=Path, help="Write formatted scorecard to file (LF line endings)")
    ap.add_argument("-q", "--quiet", action="store_true", help="Print summary line only")
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = _build_parser()
    args = ap.parse_args(argv)

    repo_root = Path(__file__).resolve().parents[1]
    default_board = repo_root / BOARD_DTS_REL
    include_dirs: list[Path] = [p.resolve() for p in args.include_dir]

    mode = args.mode
    if mode == "auto":
        if args.dtb is not None:
            mode = "fdt"
        elif args.sysfs is not None:
            mode = "sysfs"
        elif args.overlay:
            mode = "dtc"
        else:
            mode = "static"
    if args.overlay and mode != "dtc":
        print("sgl-dt-audit: --overlay is only supported in dtc mode", file=sys.stderr)
        return 2

    board_sha_res: CheckResult | None = None
    repo_res: CheckResult | None = None

    try:
        if args.check_repo:
            board_sha_res = check_board_sha(default_board, allow_modified=args.allow_modified_board)
            repo_res, _ = check_repo_hygiene(repo_root, include_dirs, allow_modified=args.allow_modified_board)

        if mode == "fdt":
            if args.dtb is None or not args.dtb.is_file():
                print(f"sgl-dt-audit: DTB file not found: {args.dtb}", file=sys.stderr)
                return 2
            snap = parse_fdt(args.dtb.read_bytes(), source_path=str(args.dtb))
        elif mode == "sysfs":
            sysfs_path = args.sysfs or Path("/sys/firmware/devicetree/base")
            snap = load_sysfs_dt(sysfs_path)
        elif mode == "dtc":
            dts_path = args.dts or default_board
            if not dts_path.is_file():
                print(f"sgl-dt-audit: DTS file not found: {dts_path}", file=sys.stderr)
                return 2
            blob, dtc_warns = compile_with_dtc(dts_path, include_dirs, overlays=args.overlay)
            snap = parse_fdt(blob, source_path=str(dts_path))
            snap.source_kind = "dtc"
            snap.framing_warnings.extend(dtc_warns)
            if dts_path.resolve() == default_board.resolve() and board_sha_res is None:
                board_sha_res = check_board_sha(dts_path, allow_modified=args.allow_modified_board)
        elif mode == "static":
            dts_path = args.dts or default_board
            if not dts_path.is_file():
                print(f"sgl-dt-audit: DTS file not found: {dts_path}", file=sys.stderr)
                return 2
            if dts_path.resolve() == default_board.resolve() and board_sha_res is None:
                board_sha_res = check_board_sha(dts_path, allow_modified=args.allow_modified_board)
            snap = parse_dts_static(
                dts_path.read_text(encoding="utf-8"),
                source_path=str(dts_path),
                include_dirs=[dts_path.parent, *include_dirs],
                base_dir=dts_path.parent,
            )
        else:
            print(f"sgl-dt-audit: unsupported mode {mode}", file=sys.stderr)
            return 2
    except (OSError, ValueError, RuntimeError, struct.error) as exc:
        print(f"sgl-dt-audit: malformed input or toolchain error: {exc}", file=sys.stderr)
        return 2

    scorecard = audit_tree(
        snap,
        profile=args.profile,
        expect_pcie4=args.expect_pcie4,
        expect_pcie5=args.expect_pcie5,
        expect_pcie6=args.expect_pcie6,
        expect_pmic_b=args.expect_pmic_b,
        board_sha_result=board_sha_res,
        repo_result=repo_res,
    )

    fmt = "json" if args.json else ("markdown" if args.markdown else args.format)
    if fmt == "json":
        output = format_json(scorecard)
    elif fmt == "markdown":
        output = format_markdown(scorecard)
    else:
        output = format_text(scorecard, quiet=args.quiet)

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(output, encoding="utf-8", newline="\n")
    sys.stdout.write(output)

    if not scorecard["ok"]:
        return 1
    if args.strict and scorecard["summary"]["warned"] > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
