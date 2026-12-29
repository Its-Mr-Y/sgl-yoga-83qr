#!/usr/bin/env python3
"""Verify local 83QR DSP firmware files and emit an offline install plan.

Reads a user-provided local firmware directory (for example an extracted
Windows DriverStore package outside Git), validates ELF/MBN headers, computes
SHA-256 digests, and generates a local install plan for:
  - qcom/glymur/LENOVO/83QR/qcadsp8480.mbn  (&remoteproc_adsp)
  - qcom/glymur/LENOVO/83QR/adsp_dtbs.elf   (&remoteproc_adsp)
  - qcom/glymur/LENOVO/83QR/qccdsp8480.mbn  (&remoteproc_cdsp)
  - qcom/glymur/LENOVO/83QR/cdsp_dtbs.elf   (&remoteproc_cdsp)

Never writes, copies, flashes, or commits firmware binaries into Git or onto
live system paths.
"""

import argparse
from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import shlex
import stat
import struct
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
TARGET_SUBDIR = Path("qcom/glymur/LENOVO/83QR")
DEFAULT_TARGET_ROOT = Path("/usr/lib/firmware")
MAX_FIRMWARE_BYTES = 256 * 1024 * 1024
MAX_PHNUM = 512
CHUNK_BYTES = 1024 * 1024

ELF_MAGIC = b"\x7fELF"
FDT_MAGIC = 0xD00DFEED
ELF_CLASS_NAMES = {1: "ELF32", 2: "ELF64"}
ELF_TYPE_NAMES = {0: "ET_NONE", 1: "ET_REL", 2: "ET_EXEC", 3: "ET_DYN", 4: "ET_CORE"}
ELF_MACHINE_NAMES = {0: "EM_NONE", 40: "EM_ARM", 164: "EM_QDSP6", 183: "EM_AARCH64"}

FIRMWARE_SPECS = (
    ("qcadsp8480.mbn", "remoteproc_adsp", "ADSP main ELF/MBN image"),
    ("adsp_dtbs.elf", "remoteproc_adsp", "ADSP device tree ELF container"),
    ("qccdsp8480.mbn", "remoteproc_cdsp", "CDSP main ELF/MBN image"),
    ("cdsp_dtbs.elf", "remoteproc_cdsp", "CDSP device tree ELF container"),
)
CROSS_MODEL_MARKERS = ("qcadsp8380.mbn", "qccdsp8380.mbn", "83ed", "x1e80100")


@dataclass(frozen=True)
class ElfInfo:
    """Parsed ELF header metadata for a Qualcomm DSP MBN/ELF binary."""

    elf_class: str
    endian: str
    e_type: str
    e_machine: int
    machine_name: str
    e_entry: int
    e_phnum: int
    e_shnum: int
    has_pt_null: bool
    has_pt_load: bool
    contains_fdt: bool


@dataclass(frozen=True)
class VerifiedFirmware:
    """Validation result and digest for a single local firmware file."""

    name: str
    remoteproc: str
    role: str
    source_path: str
    target_path: str
    size_bytes: int
    sha256: str
    elf: ElfInfo


def require(ok: bool, message: str) -> None:
    """Raise ValueError with message when an invariant fails."""
    if not ok:
        raise ValueError(message)


def is_within(path: Path, parent: Path) -> bool:
    """Return True if resolved path equals or lies inside resolved parent."""
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def ensure_outside_repo(path: Path, label: str, repo_root: Path = REPO_ROOT) -> Path:
    """Reject paths inside the Git repository so firmware never enters Git."""
    resolved = path.resolve()
    require(
        not is_within(resolved, repo_root),
        f"{label} must stay outside the Git repository ({repo_root}): {resolved}",
    )
    return resolved


def open_regular_readonly(path: Path) -> tuple[os.stat_result, int]:
    """Open a non-symlink regular file read-only without following symlinks."""
    require(not path.is_symlink(), f"Refusing symlink firmware file: {path}")
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode), f"Expected regular file: {path}")
    require(
        0 < before.st_size <= MAX_FIRMWARE_BYTES,
        f"Unexpected file size ({before.st_size} bytes) for {path.name}",
    )
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    try:
        opened = os.fstat(fd)
        require(
            stat.S_ISREG(opened.st_mode) and os.path.samestat(before, opened),
            f"File changed during open: {path}",
        )
        return opened, fd
    except Exception:
        os.close(fd)
        raise


def validate_elf_header(stream, file_size: int, filename: str) -> ElfInfo:
    """Validate ELF/MBN header, program header bounds, and basic segment tags."""
    stream.seek(0)
    ident = stream.read(16)
    require(len(ident) == 16 and ident[:4] == ELF_MAGIC, f"{filename}: missing ELF/MBN magic (\\x7fELF)")
    ei_class = ident[4]
    ei_data = ident[5]
    ei_version = ident[6]
    require(ei_class in ELF_CLASS_NAMES, f"{filename}: unsupported ELF class {ei_class}")
    require(ei_data == 1, f"{filename}: expected little-endian ELF (EI_DATA=1), got {ei_data}")
    require(ei_version == 1, f"{filename}: unsupported ELF ident version {ei_version}")

    hdr_size = 52 if ei_class == 1 else 64
    require(file_size >= hdr_size, f"{filename}: truncated ELF header ({file_size} < {hdr_size} bytes)")
    stream.seek(0)
    hdr = stream.read(hdr_size)
    require(len(hdr) == hdr_size, f"{filename}: short read on ELF header")

    if ei_class == 1:
        (
            _,
            e_type,
            e_machine,
            e_version,
            e_entry,
            e_phoff,
            _e_shoff,
            _e_flags,
            e_ehsize,
            e_phentsize,
            e_phnum,
            _e_shentsize,
            e_shnum,
            _e_shstrndx,
        ) = struct.unpack("<16sHHIIIIIHHHHHH", hdr)
        min_phent = 32
    else:
        (
            _,
            e_type,
            e_machine,
            e_version,
            e_entry,
            e_phoff,
            _e_shoff,
            _e_flags,
            e_ehsize,
            e_phentsize,
            e_phnum,
            _e_shentsize,
            e_shnum,
            _e_shstrndx,
        ) = struct.unpack("<16sHHIQQQIHHHHHH", hdr)
        min_phent = 56

    require(e_version == 1, f"{filename}: invalid ELF version {e_version}")
    require(e_ehsize >= hdr_size, f"{filename}: invalid e_ehsize {e_ehsize}")
    require(e_phnum > 0, f"{filename}: ELF contains no program headers (e_phnum=0)")
    require(e_phnum <= MAX_PHNUM, f"{filename}: excessive program header count {e_phnum}")

    has_pt_null = False
    has_pt_load = False
    contains_fdt = False

    require(e_phentsize >= min_phent, f"{filename}: invalid e_phentsize {e_phentsize}")
    require(e_phoff >= e_ehsize, f"{filename}: invalid program header offset {e_phoff}")
    ph_table_end = e_phoff + e_phnum * e_phentsize
    require(
        ph_table_end <= file_size,
        f"{filename}: truncated program header table ({ph_table_end} > {file_size})",
    )
    stream.seek(e_phoff)
    ph_bytes = stream.read(e_phnum * e_phentsize)
    require(len(ph_bytes) == e_phnum * e_phentsize, f"{filename}: short read on program headers")

    for idx in range(e_phnum):
        entry = ph_bytes[idx * e_phentsize : (idx + 1) * e_phentsize]
        if ei_class == 1:
            p_type, p_offset, _p_vaddr, _p_paddr, p_filesz, _p_memsz, _p_flags, _p_align = struct.unpack_from(
                "<8I", entry
            )
        else:
            p_type, _p_flags, p_offset, _p_vaddr, _p_paddr, p_filesz, _p_memsz, _p_align = struct.unpack_from(
                "<2I6Q", entry
            )
        if p_type == 0:
            has_pt_null = True
        elif p_type == 1:
            has_pt_load = True
            if p_filesz > 0:
                require(
                    p_offset + p_filesz <= file_size,
                    f"{filename}: truncated PT_LOAD segment {idx} ({p_offset + p_filesz} > {file_size})",
                )
            if p_filesz >= 4 and not contains_fdt:
                stream.seek(p_offset)
                magic = stream.read(4)
                if len(magic) == 4 and struct.unpack(">I", magic)[0] == FDT_MAGIC:
                    contains_fdt = True

    require(has_pt_load, f"{filename}: ELF contains no PT_LOAD segments")

    return ElfInfo(
        elf_class=ELF_CLASS_NAMES[ei_class],
        endian="little",
        e_type=ELF_TYPE_NAMES.get(e_type, f"0x{e_type:x}"),
        e_machine=e_machine,
        machine_name=ELF_MACHINE_NAMES.get(e_machine, f"0x{e_machine:x}"),
        e_entry=e_entry,
        e_phnum=e_phnum,
        e_shnum=e_shnum,
        has_pt_null=has_pt_null,
        has_pt_load=has_pt_load,
        contains_fdt=contains_fdt,
    )


def inspect_firmware_file(path: Path, remoteproc: str, role: str, target_root: Path) -> VerifiedFirmware:
    """Validate a single firmware file and compute its SHA-256 digest."""
    st, fd = open_regular_readonly(path)
    with os.fdopen(fd, "rb") as stream:
        elf = validate_elf_header(stream, st.st_size, path.name)
        stream.seek(0)
        digest = hashlib.sha256()
        total = 0
        while True:
            chunk = stream.read(CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            require(total <= MAX_FIRMWARE_BYTES, f"{path.name}: exceeded max firmware size")
            digest.update(chunk)
        require(total == st.st_size, f"{path.name}: size changed while reading")

    target_path = target_root / TARGET_SUBDIR / path.name
    return VerifiedFirmware(
        name=path.name,
        remoteproc=remoteproc,
        role=role,
        source_path=str(path.resolve()),
        target_path=str(target_path),
        size_bytes=total,
        sha256=digest.hexdigest(),
        elf=elf,
    )


def detect_cross_model_files(source_dir: Path, recursive: bool = False) -> list[str]:
    """Identify any X1 Elite (83ED / 8380) firmware markers that must not be used."""
    hits: list[str] = []
    entries = source_dir.rglob("*") if recursive else source_dir.iterdir()
    for item in entries:
        lower = str(item.relative_to(source_dir)).lower()
        if any(marker in lower for marker in CROSS_MODEL_MARKERS):
            hits.append(str(item.relative_to(source_dir)))
    return sorted(hits)


def locate_firmware(source_dir: Path, filename: str, recursive: bool = False) -> Path:
    """Locate a firmware file in source_dir without picking up cross-model files."""
    direct = source_dir / filename
    if direct.exists() or direct.is_symlink():
        return direct
    nested = source_dir / TARGET_SUBDIR / filename
    if nested.exists() or nested.is_symlink():
        return nested

    if recursive:
        matches = []
        for candidate in sorted(source_dir.rglob(filename)):
            rel_lower = str(candidate.relative_to(source_dir)).lower()
            if any(marker in rel_lower for marker in CROSS_MODEL_MARKERS):
                continue
            matches.append(candidate)
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(
                f"Ambiguous multiple matches for {filename} under {source_dir}: "
                + ", ".join(str(m.relative_to(source_dir)) for m in matches)
            )

    raise ValueError(f"Missing required 83QR firmware file: {filename} (searched {source_dir})")


def load_expected_sha256(path: Path) -> dict[str, str]:
    """Load a user-supplied JSON mapping of filename -> expected SHA-256 hex digest."""
    require(not path.is_symlink() and path.is_file(), f"Expected regular SHA-256 manifest file: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(raw, dict), "Expected JSON object mapping firmware filenames to SHA-256 digests")
    parsed: dict[str, str] = {}
    for key, value in raw.items():
        require(isinstance(key, str) and isinstance(value, str), f"Invalid digest entry for {key!r}")
        norm = value.strip().lower()
        require(
            len(norm) == 64 and all(c in "0123456789abcdef" for c in norm),
            f"Invalid SHA-256 hex digest for {key}: {value!r}",
        )
        parsed[key] = norm
    return parsed


def build_install_plan(
    source_dir: Path,
    target_root: Path = DEFAULT_TARGET_ROOT,
    expected_sha256: dict[str, str] | None = None,
    adsp_only: bool = False,
    recursive: bool = False,
    repo_root: Path = REPO_ROOT,
) -> dict:
    """Validate local DSP firmware files and produce an offline install plan."""
    require(not source_dir.is_symlink() and source_dir.is_dir(), f"Expected firmware directory: {source_dir}")
    resolved_src = source_dir.resolve()
    resolved_target = ensure_outside_repo(target_root, "Target firmware root", repo_root=repo_root)

    cross_model = detect_cross_model_files(resolved_src, recursive=False)
    require(
        not cross_model,
        "Refusing directory with X1 Elite (83ED / 8380) firmware markers: " + ", ".join(cross_model),
    )

    if expected_sha256 is not None:
        valid_names = {name for name, _, _ in FIRMWARE_SPECS}
        unknown_keys = sorted(set(expected_sha256) - valid_names)
        require(
            not unknown_keys,
            "SHA-256 manifest contains unknown firmware key(s): " + ", ".join(unknown_keys),
        )

    specs = FIRMWARE_SPECS[:2] if adsp_only else FIRMWARE_SPECS
    verified: list[VerifiedFirmware] = []
    for name, remoteproc, role in specs:
        fpath = locate_firmware(resolved_src, name, recursive=recursive)
        cur = fpath
        while cur != resolved_src:
            require(not cur.is_symlink(), f"Refusing symlink path in firmware source: {cur}")
            cur = cur.parent
        rel_lower = str(fpath.relative_to(resolved_src)).lower()
        require(
            not any(marker in rel_lower for marker in CROSS_MODEL_MARKERS),
            f"Refusing cross-model (83ED / 8380) firmware path: {fpath}",
        )
        item = inspect_firmware_file(fpath, remoteproc, role, resolved_target)
        if expected_sha256 is not None:
            require(name in expected_sha256, f"SHA-256 manifest missing entry for {name}")
            require(
                item.sha256 == expected_sha256[name],
                f"{name}: SHA-256 mismatch (got {item.sha256}, expected {expected_sha256[name]})",
            )
        verified.append(item)

    dest_dir = resolved_target / TARGET_SUBDIR
    commands = [f"sudo install -d -m 0755 {shlex.quote(str(dest_dir))}"]
    for item in verified:
        commands.append(
            f"sudo install -m 0644 {shlex.quote(item.source_path)} {shlex.quote(item.target_path)}"
        )
    checksum_lines = " ".join(f"{shlex.quote(item.sha256 + '  ' + item.target_path)}" for item in verified)
    commands.append(f"printf '%s\\n' {checksum_lines} | sha256sum -c -")

    warnings = [
        "Offline verification only: Linux compatibility and redistribution rights for vendor DSP firmware are unverified.",
        "Never commit .mbn or .elf binaries into Git.",
    ]
    if is_within(resolved_src, repo_root):
        warnings.append(
            f"Source directory {resolved_src} is inside the repository tree; move extracted binaries outside Git."
        )

    return {
        "mode": "offline-local-plan",
        "auto_installed": False,
        "board": "lenovo,yoga-slim7x-gen11",
        "model": "83QR",
        "soc": "qcom,mahua",
        "firmware_subdir": str(TARGET_SUBDIR),
        "source_dir": str(resolved_src),
        "target_root": str(resolved_target),
        "target_dir": str(dest_dir),
        "warnings": warnings,
        "files": [asdict(v) for v in verified],
        "commands": commands,
    }


def format_report(plan: dict) -> str:
    """Format a human-readable verification report and local install plan."""
    lines = [
        f"83QR DSP Firmware Verification ({plan['mode']}, auto_installed={plan['auto_installed']})",
        f"Source: {plan['source_dir']}",
        f"Target: {plan['target_dir']}",
        "",
        "Verified files:",
    ]
    for f in plan["files"]:
        elf = f["elf"]
        fdt_note = ", FDT-in-PT_LOAD" if elf["contains_fdt"] else ""
        lines.append(
            f"  - {f['name']} [{f['remoteproc']}] {f['size_bytes']} B "
            f"({elf['elf_class']} {elf['machine_name']} phnum={elf['e_phnum']}{fdt_note})"
        )
        lines.append(f"    sha256: {f['sha256']}")
        lines.append(f"    dest:   {f['target_path']}")
    lines.append("")
    lines.append("Local manual install plan (not executed):")
    for cmd in plan["commands"]:
        lines.append(f"  {cmd}")
    lines.append("")
    for warn in plan["warnings"]:
        lines.append(f"WARNING: {warn}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("source_dir", type=Path, help="Local directory containing extracted 83QR DSP firmware")
    parser.add_argument(
        "--target-root",
        type=Path,
        default=DEFAULT_TARGET_ROOT,
        help=f"Target firmware root outside Git for the install plan (default: {DEFAULT_TARGET_ROOT})",
    )
    parser.add_argument(
        "--expected-sha256",
        type=Path,
        help="Optional JSON file mapping firmware filenames to expected SHA-256 hex digests",
    )
    parser.add_argument(
        "--plan-out",
        type=Path,
        help="Optional path outside Git to write the JSON install plan",
    )
    parser.add_argument("--adsp-only", action="store_true", help="Only verify ADSP files (qcadsp8480.mbn, adsp_dtbs.elf)")
    parser.add_argument(
        "--recursive",
        action="store_true",
        help="Search subdirectories under source_dir (ignoring 83ED/x1e80100 paths)",
    )
    parser.add_argument("--json", action="store_true", help="Print verification result and install plan as JSON")
    args = parser.parse_args(argv)

    try:
        expected = load_expected_sha256(args.expected_sha256) if args.expected_sha256 is not None else None
        plan = build_install_plan(
            args.source_dir,
            target_root=args.target_root,
            expected_sha256=expected,
            adsp_only=args.adsp_only,
            recursive=args.recursive,
        )
        if args.plan_out is not None:
            require(not args.plan_out.is_symlink(), f"Refusing symlink plan output path: {args.plan_out}")
            out_path = ensure_outside_repo(args.plan_out, "Plan output path")
            require(
                out_path.suffix.lower() not in {".mbn", ".elf", ".fw", ".bin", ".tlv", ".dtb", ".dtbo"},
                f"Refusing firmware-like extension for plan output: {out_path.name}",
            )
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(plan, indent=2))
    else:
        print(format_report(plan))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
