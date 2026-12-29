#!/usr/bin/env python3
"""Stage and validate a non-destructive A/B + Recovery ESP tree for Yoga 83QR.

Manages:
  - EFI/SGL83QR/BOOTAA64.EFI (and EFI/BOOT/BOOTAA64.EFI in standalone profile)
  - SGL/{A,B,RECOV}/{SGL.EFI,YOGA.DTB,INITRD.GZ,SHA256.TXT} (8.3 uppercase paths)
  - SGL/SHA256.TXT (top-level manifest)
  - SGL/ABSTATE.BIN (512-byte CRC-32 binary state matching efi/ab-boot.h)
  - SGL/BOOT.CFG (<= 512 B ASCII key=value state for UEFI loader)
  - SGL/boot-state.json (atomic JSON state machine)
  - loader/loader.conf & loader/entries/sgl-{slot-a,slot-b,recovery}.conf

All operations work only on regular directories/files, reject symlinks and
device nodes, and write state updates atomically via temp file + fsync + replace.
"""
from __future__ import annotations

import argparse
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys
import tempfile
from typing import Any
from zlib import crc32


SLOTS = ("A", "B", "R")
SLOT_DIRS = {"A": "A", "B": "B", "R": "RECOV"}
SLOT_FILES = ("SGL.EFI", "YOGA.DTB", "INITRD.GZ")
SLOT_ENTRIES = {
    "A": "sgl-slot-a.conf",
    "B": "sgl-slot-b.conf",
    "R": "sgl-recovery.conf",
}
SLOT_TITLES = {
    "A": "Space Grade Linux (Slot A - Known Good)",
    "B": "Space Grade Linux (Slot B - Candidate)",
    "R": "Space Grade Linux (Slot R - Recovery)",
}
SLOT_LABELS = {
    "A": "known-good",
    "B": "candidate",
    "R": "recovery",
}
PROFILES = ("standalone", "dual-boot")
STATE_REL = Path("SGL/boot-state.json")
ABSTATE_REL = Path("SGL/ABSTATE.BIN")
BOOT_CFG_REL = Path("SGL/BOOT.CFG")
MANIFEST_REL = Path("SGL/SHA256.TXT")
LOADER_CONF_REL = Path("loader/loader.conf")
ENTRIES_DIR_REL = Path("loader/entries")

# Matches efi/ab-boot.h binary contract (512-byte single FAT32 sector).
AB_MAGIC = 0x414C4753  # 'SGLA' little-endian
AB_VERSION = 1
AB_SECTOR_SIZE = 512
AB_CRC_LEN = 508
AB_SLOT_INDEX = {"A": 0, "B": 1, "R": 2}
AB_SLOT_NONE = 0xFF
AB_MODE_NORMAL = 0
AB_MODE_RECOVERY = 1
AB_FLAG_DEFAULT = 0x07  # MENU_ENABLED | RECOV_FALLBACK | WDT_REQUIRED
QCOM_WDT_MAX_SEC = 32
DEFAULT_WDT_SEC = 30
DEFAULT_MENU_SEC = 3

DEFAULT_MAX_TRIES = 3
MAX_ALLOWED_TRIES = 7  # SGL_AB_MAX_TRIES in efi/ab-boot.h
MAX_BOOT_CFG_BYTES = 512
MIN_THERMAL_CRIT_MC = 75000
MAX_THERMAL_CRIT_MC = 115000
EC_RESET_GPIO_RANGE = (65, 1)
BASE_CMDLINE = (
    "acpi=off console=tty0 loglevel=7 panic=15 "
    "clk_ignore_unused pd_ignore_unused regulator_ignore_unused "
    "efi=noruntime earlycon=efifb keep_bootcon"
)
_83_PART_RE = re.compile(r"^[A-Z0-9_~-]{1,8}(\.[A-Z0-9_~-]{1,3})?$")


def require(ok: bool, reason: str) -> None:
    if not ok:
        raise ValueError(reason)


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def _slot_dir(esp: Path, slot: str) -> Path:
    return esp / "SGL" / SLOT_DIRS[slot]


def _ensure_safe_path(path: Path, *, must_exist: bool = False, allow_existing: bool = True) -> None:
    raw = str(path)
    require(bool(raw), "Empty path")
    norm = os.path.normpath(raw)
    require(
        raw != "/dev" and not raw.startswith("/dev/") and norm != "/dev" and not norm.startswith("/dev/"),
        f"Refusing device path: {path}",
    )
    require(not path.is_symlink(), f"Refusing symlink: {path}")
    for parent in path.parents:
        if parent.is_symlink():
            raise ValueError(f"Refusing symlinked parent directory: {parent}")
    if must_exist:
        require(os.path.lexists(path), f"Missing path: {path}")
        st = os.lstat(path)
        require(not stat.S_ISLNK(st.st_mode), f"Refusing symlink: {path}")
        require(
            not (
                stat.S_ISBLK(st.st_mode)
                or stat.S_ISCHR(st.st_mode)
                or stat.S_ISFIFO(st.st_mode)
                or stat.S_ISSOCK(st.st_mode)
            ),
            f"Refusing special file: {path}",
        )
    elif not allow_existing:
        require(not os.path.lexists(path), f"Target already exists: {path}")


def _read_regular_bytes(path: Path) -> bytes:
    _ensure_safe_path(path, must_exist=True)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode), f"Expected regular file: {path}")
        with os.fdopen(fd, "rb") as stream:
            fd = -1
            return stream.read()
    finally:
        if fd >= 0:
            os.close(fd)


def _fsync_dir(directory: Path) -> None:
    if os.name != "posix":
        return
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(directory, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    _ensure_safe_path(target, must_exist=False, allow_existing=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    _ensure_safe_path(target.parent, must_exist=True)
    require(target.parent.is_dir(), f"Expected directory: {target.parent}")

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.tmp.",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, target)
        tmp_path = None
        _fsync_dir(target.parent)
    finally:
        if tmp_path is not None and os.path.lexists(tmp_path):
            tmp_path.unlink()


def _check_no_symlinks_in_tree(root: Path) -> None:
    _ensure_safe_path(root, must_exist=True)
    require(root.is_dir(), f"Expected directory: {root}")
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        base = Path(dirpath)
        for name in dirnames + filenames:
            candidate = base / name
            st = os.lstat(candidate)
            require(not stat.S_ISLNK(st.st_mode), f"Symlink forbidden in ESP tree: {candidate}")
            require(
                stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode),
                f"Special file forbidden in ESP tree: {candidate}",
            )


def _check_83_relpath(rel_posix: str) -> None:
    for part in rel_posix.split("/"):
        require(bool(_83_PART_RE.match(part)), f"Non-8.3 FAT32 component in {rel_posix}: {part}")


def validate_efi_loader(data: bytes, name: str = "BOOTAA64.EFI") -> None:
    """Validate an ARM64 PE32+ UEFI application binary (not a Linux kernel Image)."""
    require(len(data) >= 256, f"{name}: file too small")
    require(data[:2] == b"MZ" and data[56:60] != b"ARM\x64", f"{name}: expected separate EFI loader")
    pe = _u32(data, 60)
    require(pe + 120 <= len(data), f"{name}: truncated PE header")
    require(
        data[pe:pe + 6] == b"PE\0\0\x64\xaa"
        and data[pe + 24:pe + 26] == b"\x0b\x02"
        and data[pe + 92:pe + 94] == b"\x0a\x00",
        f"{name}: not an ARM64 PE32+ EFI application",
    )
    entry = _u32(data, pe + 40)
    sections, optional = struct.unpack_from("<H12xH", data, pe + 6)
    require(pe + 24 + optional + 40 * sections <= len(data), f"{name}: truncated section table")
    for i in range(sections):
        section = pe + 24 + optional + 40 * i
        rva, size, raw = struct.unpack_from("<III", data, section + 12)
        chars = _u32(data, section + 36)
        if rva <= entry < rva + size and raw + size <= len(data) and (chars & 0x20000000):
            return
    raise ValueError(f"{name}: entry point outside executable sections")


def validate_linux_efi(data: bytes, name: str = "SGL.EFI") -> None:
    """Validate an ARM64 Linux EFI stub Image."""
    require(len(data) >= 256, f"{name}: file too small")
    require(data[:2] == b"MZ" and data[56:60] == b"ARM\x64", f"{name}: expected ARM64 Linux Image")
    pe = _u32(data, 60)
    require(pe + 96 <= len(data), f"{name}: truncated PE header")
    require(
        data[pe:pe + 6] == b"PE\0\0\x64\xaa"
        and data[pe + 24:pe + 26] == b"\x0b\x02"
        and data[pe + 92:pe + 94] == b"\x0a\x00"
        and 0 < _u32(data, pe + 40) < len(data),
        f"{name}: invalid ARM64 PE32+ EFI stub header",
    )


def validate_initrd(data: bytes, name: str = "INITRD.GZ") -> None:
    """Validate a gzip-compressed initramfs archive."""
    require(len(data) >= 18 and data[:3] == b"\x1f\x8b\x08", f"{name}: bad gzip header")
    try:
        raw = gzip.decompress(data)
    except (OSError, EOFError, ValueError) as exc:
        raise ValueError(f"{name}: corrupt gzip stream: {exc}") from exc
    require(len(raw) > 0, f"{name}: empty initramfs payload")


def parse_fdt(data: bytes) -> dict[str, dict[str, bytes]]:
    """Parse a flattened device tree blob without external tools."""
    require(len(data) >= 40, "DTB too small")
    magic, size, pos, strings, _, _, _, _, slen, nlen = struct.unpack_from(">10I", data)
    end = pos + nlen
    require(
        magic == 0xd00dfeed and size == len(data) and end <= size and strings + slen <= size,
        "Invalid DTB header or bounds",
    )
    stack: list[str] = []
    props: dict[str, dict[str, bytes]] = {}
    while pos + 4 <= end:
        (token,) = struct.unpack_from(">I", data, pos)
        pos += 4
        if token == 1:
            stop = data.index(b"\0", pos, end)
            stack.append(data[pos:stop].decode("ascii"))
            path = "/".join(stack) or "/"
            require(path not in props, f"Duplicate DTB node: {path}")
            props[path] = {}
            pos = (stop + 4) & ~3
        elif token == 2:
            require(bool(stack), "Unbalanced DTB end-node token")
            stack.pop()
        elif token == 3:
            length, offset = struct.unpack_from(">II", data, pos)
            pos += 8
            require(bool(stack) and pos + length <= end and offset < slen, "Invalid DTB property")
            str_end = data.index(b"\0", strings + offset, strings + slen)
            key = data[strings + offset:str_end].decode("ascii")
            path = "/".join(stack) or "/"
            require(key not in props[path], f"Duplicate DTB property {path}:{key}")
            props[path][key] = data[pos:pos + length]
            pos = (pos + length + 3) & ~3
        elif token == 9:
            require(not stack, "Unterminated DTB nodes")
            return props
        else:
            require(token == 4, f"Unknown DTB token: {token}")
    raise ValueError("Missing FDT_END token")


def validate_dtb(data: bytes, *, strict_mahua: bool = False, name: str = "YOGA.DTB") -> None:
    """Validate FDT structure, thermal trip ceiling, EC-reset GPIO, regulators, GENI sharing, and optional Mahua topology."""
    try:
        props = parse_fdt(data)
    except (ValueError, UnicodeDecodeError, struct.error) as exc:
        raise ValueError(f"{name}: {exc}") from exc

    require("/" in props, f"{name}: missing root node")

    for path, node in props.items():
        if ("/thermal-zones/" in path and node.get("type") == b"critical\0") or (
            "/thermal-zones/" in path and path.endswith("/trips/trip-point-crit")
        ):
            raw_temp = node.get("temperature")
            require(raw_temp is not None and len(raw_temp) == 4, f"{name}: malformed critical trip at {path}")
            temp_mc = struct.unpack(">I", raw_temp)[0]
            require(
                MIN_THERMAL_CRIT_MC <= temp_mc <= MAX_THERMAL_CRIT_MC,
                f"{name}: out-of-spec critical thermal trip {temp_mc} mC at {path}",
            )

        for reg_key in ("regulator-min-microvolt", "regulator-max-microvolt"):
            if reg_key in node:
                require(len(node[reg_key]) == 4, f"{name}: malformed {reg_key} at {path}")
                uv = struct.unpack(">I", node[reg_key])[0]
                require(uv <= 5500000, f"{name}: unsafe regulator voltage {uv} uV ({reg_key}) at {path}")
        if "regulator-min-microvolt" in node and "regulator-max-microvolt" in node:
            lo = struct.unpack(">I", node["regulator-min-microvolt"])[0]
            hi = struct.unpack(">I", node["regulator-max-microvolt"])[0]
            require(lo <= hi, f"{name}: inverted regulator voltage range {lo} > {hi} at {path}")

    shared_groups: dict[tuple[str, str], list[str]] = {}
    for path, node in props.items():
        parent, _, child = path.rpartition("/")
        if "@" in child and "reg" in node:
            shared_groups.setdefault((parent, child.split("@")[-1]), []).append(path)
    for group in shared_groups.values():
        if len(group) < 2:
            continue
        enabled = [n for n in group if props[n].get("status", b"okay\0") in (b"okay\0", b"ok\0")]
        require(len(enabled) <= 1, f"{name}: dual-enabled shared-address nodes {enabled}")

    compat = props["/"].get("compatible", b"")
    pinctrl = props.get("/soc@0/pinctrl@f100000")
    if pinctrl is not None or strict_mahua or b"lenovo,yoga-slim7x-gen11\0" in compat:
        require(pinctrl is not None, f"{name}: missing /soc@0/pinctrl@f100000")
        raw_gpio = pinctrl.get("gpio-reserved-ranges")
        require(
            raw_gpio is not None and len(raw_gpio) >= 8 and len(raw_gpio) % 8 == 0,
            f"{name}: missing gpio-reserved-ranges",
        )
        pairs = [struct.unpack_from(">2I", raw_gpio, i) for i in range(0, len(raw_gpio), 8)]
        require(
            EC_RESET_GPIO_RANGE in pairs,
            f"{name}: missing EC reset GPIO reservation {EC_RESET_GPIO_RANGE}",
        )

    if strict_mahua or b"qcom,mahua\0" in compat:
        require(
            compat == b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0",
            f"{name}: expected Yoga 83QR Mahua compatible",
        )
        cpus = {
            p: n for p, n in props.items()
            if p.startswith("/cpus/cpu@") and p.count("/") == 2
        }
        require(len(cpus) == 12, f"{name}: expected 12 Mahua CPUs, got {len(cpus)}")
        for cluster in range(2):
            for core in range(6):
                mpidr = (cluster << 16) | (core << 8)
                cpu_node = cpus.get(f"/cpus/cpu@{mpidr:x}")
                map_node = props.get(f"/cpus/cpu-map/cluster{cluster}/core{core}")
                require(cpu_node is not None and map_node is not None, f"{name}: missing cpu@{mpidr:x}")
                require(
                    int.from_bytes(cpu_node.get("reg", b""), "big") == mpidr
                    and cpu_node.get("phandle") == map_node.get("cpu"),
                    f"{name}: cpu-map mismatch at cluster{cluster}/core{core}",
                )
        spmi0 = "/soc@0/arbiter@c400000/spmi@c426000"
        for bad_pmic in ("pmic@3", "pmic@8", "pmic@9"):
            require(f"{spmi0}/{bad_pmic}" not in props, f"{name}: phantom cluster2 {bad_pmic}")


def validate_slot_payloads(slot_dir: Path, *, strict_mahua: bool = False) -> dict[str, str]:
    """Validate SGL.EFI, YOGA.DTB, and INITRD.GZ in a slot directory and return SHA-256 digests."""
    _ensure_safe_path(slot_dir, must_exist=True)
    require(slot_dir.is_dir(), f"Expected slot directory: {slot_dir}")

    digests: dict[str, str] = {}
    validators = {
        "SGL.EFI": validate_linux_efi,
        "YOGA.DTB": lambda b, name: validate_dtb(b, strict_mahua=strict_mahua, name=name),
        "INITRD.GZ": validate_initrd,
    }
    for fname in SLOT_FILES:
        fpath = slot_dir / fname
        blob = _read_regular_bytes(fpath)
        validators[fname](blob, fname)
        digests[fname] = _digest(blob)
    return digests


def _render_slot_manifest(digests: dict[str, str]) -> bytes:
    return "".join(f"{digests[name]}  {name}\n" for name in SLOT_FILES).encode("ascii")


def _effective_boot_slot(state: dict[str, Any]) -> str:
    if (
        state.get("pending_slot") == "B"
        and int(state.get("try_count", 0)) > 0
        and not bool(state.get("boot_confirmed", False))
    ):
        return "B"
    return str(state["active_slot"])


def _slot_cfg_metrics(state: dict[str, Any]) -> dict[str, tuple[int, int, int]]:
    b_testing = state["pending_slot"] == "B" and not state["boot_confirmed"]
    b_armed = b_testing and state["try_count"] > 0
    a_prio = 10 if (b_armed or state["active_slot"] != "A") else 15
    b_prio = 15 if b_armed else (12 if state["slots"]["B"]["status"] == "promoted" else 0)
    b_tries = int(state["try_count"]) if b_testing else 0
    b_ok = 1 if state["slots"]["B"]["status"] in ("good", "promoted") else 0
    return {
        "A": (a_prio, 0, 1),
        "B": (b_prio, b_tries, b_ok),
        "R": (1, 0, 1),
    }


def _render_boot_cfg(state: dict[str, Any]) -> bytes:
    default_slot = _effective_boot_slot(state)
    metrics = _slot_cfg_metrics(state)
    lines = [
        f"active_slot={'RECOV' if default_slot == 'R' else default_slot}",
        f"oneshot_slot={'B' if (state['pending_slot'] == 'B' and state['try_count'] > 0) else 'NONE'}",
        f"boot_mode={'RECOVERY' if default_slot == 'R' else 'NORMAL'}",
        f"menu_timeout_sec={DEFAULT_MENU_SEC}",
        f"wdt_timeout_sec={state.get('wdt_timeout_sec', DEFAULT_WDT_SEC)}",
        f"slot_a_priority={metrics['A'][0]}",
        f"slot_a_tries={metrics['A'][1]}",
        f"slot_a_ok={metrics['A'][2]}",
        f"slot_b_priority={metrics['B'][0]}",
        f"slot_b_tries={metrics['B'][1]}",
        f"slot_b_ok={metrics['B'][2]}",
        f"recov_priority={metrics['R'][0]}",
        f"recov_ok={metrics['R'][2]}",
        "state_file=\\SGL\\ABSTATE.BIN",
        "slot_a_dir=\\SGL\\A",
        "slot_b_dir=\\SGL\\B",
        "recov_dir=\\SGL\\RECOV",
        "sgl_loader=\\EFI\\SGL83QR\\BOOTAA64.EFI",
        "win_loader=\\EFI\\Microsoft\\Boot\\bootmgfw.efi",
    ]
    data = ("\n".join(lines) + "\n").encode("ascii")
    require(len(data) <= MAX_BOOT_CFG_BYTES, f"BOOT.CFG exceeds {MAX_BOOT_CFG_BYTES} bytes")
    return data


def _render_abstate_bin(state: dict[str, Any]) -> bytes:
    """Serialize 512-byte sgl_ab_state_t matching efi/ab-boot.h."""
    default_slot = _effective_boot_slot(state)
    metrics = _slot_cfg_metrics(state)
    oneshot = AB_SLOT_INDEX["B"] if (state["pending_slot"] == "B" and state["try_count"] > 0) else AB_SLOT_NONE
    boot_mode = AB_MODE_RECOVERY if default_slot == "R" else AB_MODE_NORMAL

    buf = bytearray(AB_SECTOR_SIZE)
    struct.pack_into(
        "<IHHIBBBB",
        buf,
        0,
        AB_MAGIC,
        AB_VERSION,
        AB_SECTOR_SIZE,
        int(state.get("seq", 1)),
        AB_SLOT_INDEX[default_slot],
        AB_SLOT_INDEX[default_slot],
        oneshot,
        boot_mode,
    )
    for idx, slot in enumerate(SLOTS):
        prio, tries, ok = metrics[slot]
        prefix = bytes.fromhex(state["slots"][slot]["sha256"]["SGL.EFI"][:16])
        struct.pack_into("<BBBBI8s", buf, 16 + idx * 16, prio, tries, ok, 0, 0, prefix)

    struct.pack_into(
        "<HHII",
        buf,
        64,
        int(state.get("wdt_timeout_sec", DEFAULT_WDT_SEC)),
        DEFAULT_MENU_SEC,
        AB_FLAG_DEFAULT,
        int(state.get("rollback_count", 0)),
    )
    checksum = crc32(buf[:AB_CRC_LEN]) & 0xFFFFFFFF
    struct.pack_into("<I", buf, AB_CRC_LEN, checksum)
    return bytes(buf)


def _render_loader_conf(default_slot: str, timeout: int = 5) -> bytes:
    require(default_slot in SLOTS, f"Invalid default slot: {default_slot}")
    return (
        f"default {SLOT_ENTRIES[default_slot]}\n"
        f"timeout {timeout}\n"
        "console-mode keep\n"
        "editor no\n"
    ).encode("ascii")


def _render_bls_entry(slot: str, cmdline: str = BASE_CMDLINE) -> bytes:
    require(slot in SLOTS, f"Invalid slot: {slot}")
    require("\r" not in cmdline and "\n" not in cmdline, "Invalid newline in cmdline")
    sdir = SLOT_DIRS[slot]
    extra = f"sgl.slot={slot}"
    if slot == "R":
        extra += " sgl.recovery=1 single"
    options = f"{cmdline} {extra}".strip()
    return (
        f"title      {SLOT_TITLES[slot]}\n"
        f"linux      /SGL/{sdir}/SGL.EFI\n"
        f"initrd     /SGL/{sdir}/INITRD.GZ\n"
        f"devicetree /SGL/{sdir}/YOGA.DTB\n"
        f"options    {options}\n"
    ).encode("ascii")


def _tracked_esp_files(esp: Path) -> list[Path]:
    tracked: list[Path] = []
    for rel in (
        Path("EFI/SGL83QR/BOOTAA64.EFI"),
        Path("EFI/BOOT/BOOTAA64.EFI"),
        LOADER_CONF_REL,
    ):
        candidate = esp / rel
        if os.path.lexists(candidate):
            tracked.append(candidate)
    for slot in SLOTS:
        sdir = SLOT_DIRS[slot]
        for fname in (*SLOT_FILES, "SHA256.TXT"):
            tracked.append(esp / "SGL" / sdir / fname)
        tracked.append(esp / ENTRIES_DIR_REL / SLOT_ENTRIES[slot])
    return sorted(set(tracked), key=lambda p: p.relative_to(esp).as_posix())


def _render_top_manifest(esp: Path) -> bytes:
    lines = []
    for path in _tracked_esp_files(esp):
        rel = path.relative_to(esp).as_posix()
        lines.append(f"{_digest(_read_regular_bytes(path))}  {rel}\n")
    return "".join(lines).encode("ascii")


def _sync_state_and_manifests(esp: Path, state: dict[str, Any], *, timeout: int = 5) -> None:
    default_slot = _effective_boot_slot(state)
    _atomic_write_bytes(esp / LOADER_CONF_REL, _render_loader_conf(default_slot, timeout=timeout))
    _atomic_write_bytes(esp / BOOT_CFG_REL, _render_boot_cfg(state))
    _atomic_write_bytes(esp / ABSTATE_REL, _render_abstate_bin(state))
    _atomic_write_bytes(esp / STATE_REL, (json.dumps(state, indent=2, sort_keys=False) + "\n").encode("utf-8"))
    _atomic_write_bytes(esp / MANIFEST_REL, _render_top_manifest(esp))


def _validate_state_dict(state: dict[str, Any]) -> None:
    require(isinstance(state, dict), "State must be a JSON object")
    require(state.get("version") == 1, f"Unsupported state version: {state.get('version')}")
    require(state.get("active_slot") in SLOTS, f"Invalid active_slot: {state.get('active_slot')}")
    require(state.get("pending_slot") in (None, "B"), f"Invalid pending_slot: {state.get('pending_slot')}")
    require(state.get("recovery_slot") == "R", f"Invalid recovery_slot: {state.get('recovery_slot')}")
    wdt_sec = state.get("wdt_timeout_sec", DEFAULT_WDT_SEC)
    require(
        isinstance(wdt_sec, int) and not isinstance(wdt_sec, bool) and 1 <= wdt_sec <= QCOM_WDT_MAX_SEC,
        f"Invalid wdt_timeout_sec (must be 1..{QCOM_WDT_MAX_SEC}): {wdt_sec}",
    )
    max_tries = state.get("max_tries")
    try_count = state.get("try_count")
    require(
        isinstance(max_tries, int) and not isinstance(max_tries, bool) and 1 <= max_tries <= MAX_ALLOWED_TRIES,
        f"Invalid max_tries: {max_tries}",
    )
    require(
        isinstance(try_count, int) and not isinstance(try_count, bool) and 0 <= try_count <= max_tries,
        f"Invalid try_count: {try_count}",
    )
    require(isinstance(state.get("boot_confirmed"), bool), "boot_confirmed must be a boolean")
    slots = state.get("slots")
    require(isinstance(slots, dict) and set(slots.keys()) == set(SLOTS), "slots must contain A, B, R")
    for slot in SLOTS:
        meta = slots[slot]
        require(isinstance(meta, dict), f"Slot {slot} metadata must be an object")
        require(meta.get("boot_entry") == SLOT_ENTRIES[slot], f"Slot {slot} boot_entry mismatch")
        hashes = meta.get("sha256")
        require(isinstance(hashes, dict) and set(hashes.keys()) == set(SLOT_FILES), f"Slot {slot} sha256 keys mismatch")


def load_state(esp: Path) -> dict[str, Any]:
    raw = _read_regular_bytes(esp / STATE_REL)
    state = json.loads(raw.decode("utf-8"))
    _validate_state_dict(state)
    return state


def _validate_esp_for_mutation(esp: Path) -> None:
    _check_no_symlinks_in_tree(esp)
    for required in (
        STATE_REL,
        ABSTATE_REL,
        BOOT_CFG_REL,
        LOADER_CONF_REL,
        Path("SGL/A"),
        Path("SGL/B"),
        Path("SGL/RECOV"),
    ):
        require((esp / required).exists(), f"Missing {required} in staged ESP {esp}")


def _write_slot_files(
    slot_dir: Path,
    blobs: dict[str, bytes],
    *,
    strict_mahua: bool = False,
) -> dict[str, str]:
    validate_linux_efi(blobs["SGL.EFI"], "SGL.EFI")
    validate_dtb(blobs["YOGA.DTB"], strict_mahua=strict_mahua, name="YOGA.DTB")
    validate_initrd(blobs["INITRD.GZ"], "INITRD.GZ")
    digests = {name: _digest(blobs[name]) for name in SLOT_FILES}
    for name in SLOT_FILES:
        _atomic_write_bytes(slot_dir / name, blobs[name])
    _atomic_write_bytes(slot_dir / "SHA256.TXT", _render_slot_manifest(digests))
    return digests


def stage_esp(
    output: Path,
    *,
    loader_efi: Path,
    slot_a_kernel: Path,
    slot_a_dtb: Path,
    slot_a_initrd: Path,
    slot_b_kernel: Path | None = None,
    slot_b_dtb: Path | None = None,
    slot_b_initrd: Path | None = None,
    slot_r_kernel: Path | None = None,
    slot_r_dtb: Path | None = None,
    slot_r_initrd: Path | None = None,
    profile: str = "standalone",
    max_tries: int = DEFAULT_MAX_TRIES,
    wdt_timeout_sec: int = DEFAULT_WDT_SEC,
    cmdline: str = BASE_CMDLINE,
    strict_mahua: bool = False,
) -> dict[str, Any]:
    """Create a new A/B + Recovery ESP staging tree and verify all outputs."""
    require(profile in PROFILES, f"Unsupported profile: {profile}")
    require(1 <= max_tries <= MAX_ALLOWED_TRIES, f"tries must be 1..{MAX_ALLOWED_TRIES}")
    require(1 <= wdt_timeout_sec <= QCOM_WDT_MAX_SEC, f"wdt-timeout must be 1..{QCOM_WDT_MAX_SEC}")
    _ensure_safe_path(output, allow_existing=False)

    loader_blob = _read_regular_bytes(loader_efi)
    validate_efi_loader(loader_blob, loader_efi.name)

    a_blobs = {
        "SGL.EFI": _read_regular_bytes(slot_a_kernel),
        "YOGA.DTB": _read_regular_bytes(slot_a_dtb),
        "INITRD.GZ": _read_regular_bytes(slot_a_initrd),
    }
    b_inputs = (slot_b_kernel, slot_b_dtb, slot_b_initrd)
    if any(p is not None for p in b_inputs):
        require(all(p is not None for p in b_inputs), "Provide all three Slot B files or none")
        b_blobs = {
            "SGL.EFI": _read_regular_bytes(slot_b_kernel),  # type: ignore[arg-type]
            "YOGA.DTB": _read_regular_bytes(slot_b_dtb),    # type: ignore[arg-type]
            "INITRD.GZ": _read_regular_bytes(slot_b_initrd),  # type: ignore[arg-type]
        }
    else:
        b_blobs = dict(a_blobs)

    r_inputs = (slot_r_kernel, slot_r_dtb, slot_r_initrd)
    if any(p is not None for p in r_inputs):
        require(all(p is not None for p in r_inputs), "Provide all three Slot R files or none")
        r_blobs = {
            "SGL.EFI": _read_regular_bytes(slot_r_kernel),  # type: ignore[arg-type]
            "YOGA.DTB": _read_regular_bytes(slot_r_dtb),    # type: ignore[arg-type]
            "INITRD.GZ": _read_regular_bytes(slot_r_initrd),  # type: ignore[arg-type]
        }
    else:
        r_blobs = dict(a_blobs)

    output.mkdir(parents=False, exist_ok=False)
    _atomic_write_bytes(output / "EFI/SGL83QR/BOOTAA64.EFI", loader_blob)
    if profile == "standalone":
        _atomic_write_bytes(output / "EFI/BOOT/BOOTAA64.EFI", loader_blob)

    slot_hashes = {
        "A": _write_slot_files(_slot_dir(output, "A"), a_blobs, strict_mahua=strict_mahua),
        "B": _write_slot_files(_slot_dir(output, "B"), b_blobs, strict_mahua=strict_mahua),
        "R": _write_slot_files(_slot_dir(output, "R"), r_blobs, strict_mahua=strict_mahua),
    }

    for slot in SLOTS:
        _atomic_write_bytes(
            output / ENTRIES_DIR_REL / SLOT_ENTRIES[slot],
            _render_bls_entry(slot, cmdline=cmdline),
        )

    state: dict[str, Any] = {
        "version": 1,
        "seq": 1,
        "profile": profile,
        "active_slot": "A",
        "pending_slot": None,
        "try_count": 0,
        "max_tries": max_tries,
        "boot_confirmed": True,
        "recovery_slot": "R",
        "wdt_timeout_sec": wdt_timeout_sec,
        "rollback_count": 0,
        "last_action": "stage",
        "rollback_reason": None,
        "slots": {
            slot: {
                "status": "good" if slot == "A" else ("recovery" if slot == "R" else "staged"),
                "label": SLOT_LABELS[slot],
                "boot_entry": SLOT_ENTRIES[slot],
                "sha256": slot_hashes[slot],
            }
            for slot in SLOTS
        },
    }
    _sync_state_and_manifests(output, state)
    return verify_esp(output, strict_mahua=strict_mahua)


def stage_b(
    esp: Path,
    *,
    kernel: Path | None = None,
    dtb: Path | None = None,
    initrd: Path | None = None,
    tries: int = DEFAULT_MAX_TRIES,
    strict_mahua: bool = False,
) -> dict[str, Any]:
    """Stage or arm Slot B as an experimental boot candidate with try_count=tries."""
    require(1 <= tries <= MAX_ALLOWED_TRIES, f"tries must be 1..{MAX_ALLOWED_TRIES}")
    _validate_esp_for_mutation(esp)
    state = load_state(esp)

    # Known-good Slot A must remain intact before staging an experimental Slot B.
    a_dir = _slot_dir(esp, "A")
    a_hashes = validate_slot_payloads(a_dir, strict_mahua=strict_mahua)
    require(
        a_hashes == state["slots"]["A"]["sha256"]
        and _read_regular_bytes(a_dir / "SHA256.TXT") == _render_slot_manifest(a_hashes),
        "Refusing stage-b: Slot A integrity check failed",
    )

    b_dir = _slot_dir(esp, "B")
    inputs = (kernel, dtb, initrd)
    if any(p is not None for p in inputs):
        require(all(p is not None for p in inputs), "Provide all three --kernel/--dtb/--initrd or none")
        b_blobs = {
            "SGL.EFI": _read_regular_bytes(kernel),  # type: ignore[arg-type]
            "YOGA.DTB": _read_regular_bytes(dtb),    # type: ignore[arg-type]
            "INITRD.GZ": _read_regular_bytes(initrd),  # type: ignore[arg-type]
        }
        b_hashes = _write_slot_files(b_dir, b_blobs, strict_mahua=strict_mahua)
    else:
        b_hashes = validate_slot_payloads(b_dir, strict_mahua=strict_mahua)
        _atomic_write_bytes(b_dir / "SHA256.TXT", _render_slot_manifest(b_hashes))

    state["seq"] = int(state.get("seq", 1)) + 1
    state["active_slot"] = "A"
    state["pending_slot"] = "B"
    state["try_count"] = tries
    state["max_tries"] = tries
    state["boot_confirmed"] = False
    state["last_action"] = "stage-b"
    state["rollback_reason"] = None
    state["slots"]["B"]["status"] = "testing"
    state["slots"]["B"]["sha256"] = b_hashes

    _sync_state_and_manifests(esp, state)
    return state


def rollback(
    esp: Path,
    *,
    reason: str = "manual",
    to_recovery: bool = False,
    strict_mahua: bool = False,
) -> dict[str, Any]:
    """Roll back active boot target to Slot A (or Slot R with --to-recovery)."""
    _validate_esp_for_mutation(esp)
    state = load_state(esp)
    target = "R" if to_recovery else "A"
    target_dir = _slot_dir(esp, target)

    target_hashes = validate_slot_payloads(target_dir, strict_mahua=strict_mahua)
    require(
        target_hashes == state["slots"][target]["sha256"]
        and _read_regular_bytes(target_dir / "SHA256.TXT") == _render_slot_manifest(target_hashes),
        f"Rollback target Slot {target} failed integrity verification",
    )

    state["seq"] = int(state.get("seq", 1)) + 1
    state["active_slot"] = target
    state["pending_slot"] = None
    state["try_count"] = 0
    state["boot_confirmed"] = True
    state["rollback_count"] = int(state.get("rollback_count", 0)) + 1
    state["last_action"] = "rollback"
    state["rollback_reason"] = reason
    if state["slots"]["B"]["status"] == "testing":
        state["slots"]["B"]["status"] = "failed" if reason == "tries-exhausted" else "rolled-back"

    _sync_state_and_manifests(esp, state)
    return state


def decrement_try(esp: Path, *, strict_mahua: bool = False) -> dict[str, Any]:
    """Consume one boot attempt for pending Slot B, or roll back to Slot A when exhausted."""
    _validate_esp_for_mutation(esp)
    state = load_state(esp)

    if state["pending_slot"] != "B" or state["boot_confirmed"]:
        return {**state, "selected_slot": state["active_slot"]}

    b_dir = _slot_dir(esp, "B")
    try:
        b_hashes = validate_slot_payloads(b_dir, strict_mahua=strict_mahua)
        require(
            b_hashes == state["slots"]["B"]["sha256"]
            and _read_regular_bytes(b_dir / "SHA256.TXT") == _render_slot_manifest(b_hashes),
            "Slot B checksum mismatch",
        )
    except ValueError:
        rolled = rollback(esp, reason="integrity-error", strict_mahua=strict_mahua)
        return {**rolled, "selected_slot": rolled["active_slot"]}

    if state["try_count"] > 0:
        state["seq"] = int(state.get("seq", 1)) + 1
        state["try_count"] -= 1
        state["last_action"] = "decrement-try"
        _sync_state_and_manifests(esp, state)
        return {**state, "selected_slot": "B"}

    rolled = rollback(esp, reason="tries-exhausted", strict_mahua=strict_mahua)
    return {**rolled, "selected_slot": rolled["active_slot"]}


def promote(esp: Path, *, strict_mahua: bool = False) -> dict[str, Any]:
    """Promote verified Slot B candidate to known-good Slot A after boot confirmation."""
    _validate_esp_for_mutation(esp)
    state = load_state(esp)
    require(state["pending_slot"] == "B", "No pending Slot B candidate to promote")

    b_dir = _slot_dir(esp, "B")
    b_hashes = validate_slot_payloads(b_dir, strict_mahua=strict_mahua)
    require(
        b_hashes == state["slots"]["B"]["sha256"]
        and _read_regular_bytes(b_dir / "SHA256.TXT") == _render_slot_manifest(b_hashes),
        "Slot B failed integrity verification; refusing promote",
    )

    b_blobs = {name: _read_regular_bytes(b_dir / name) for name in SLOT_FILES}
    a_hashes = _write_slot_files(_slot_dir(esp, "A"), b_blobs, strict_mahua=strict_mahua)

    state["seq"] = int(state.get("seq", 1)) + 1
    state["active_slot"] = "A"
    state["pending_slot"] = None
    state["try_count"] = 0
    state["boot_confirmed"] = True
    state["last_action"] = "promote"
    state["rollback_reason"] = None
    state["slots"]["A"]["status"] = "good"
    state["slots"]["A"]["sha256"] = a_hashes
    state["slots"]["B"]["status"] = "promoted"

    _sync_state_and_manifests(esp, state)
    return state


def _parse_kv_file(raw: bytes) -> dict[str, str]:
    require(b"\r" not in raw, "Expected LF line endings")
    result: dict[str, str] = {}
    for line in raw.decode("ascii").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        require("=" in line, f"Malformed key=value line: {line}")
        k, v = line.split("=", 1)
        result[k.strip()] = v.strip()
    return result


def _parse_bls_entry(raw: bytes) -> dict[str, str]:
    require(b"\r" not in raw, "Expected LF line endings in BLS entry")
    fields: dict[str, str] = {}
    for line in raw.decode("utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split(None, 1)
        require(len(parts) == 2, f"Malformed BLS line: {line}")
        fields[parts[0]] = parts[1].strip()
    return fields


def verify_esp(esp: Path, *, strict_mahua: bool = False) -> dict[str, Any]:
    """Read-only validation of the complete A/B + Recovery ESP tree."""
    _check_no_symlinks_in_tree(esp)
    state = load_state(esp)

    # Validate UEFI bootloader(s).
    primary_efi = esp / "EFI/SGL83QR/BOOTAA64.EFI"
    validate_efi_loader(_read_regular_bytes(primary_efi), "EFI/SGL83QR/BOOTAA64.EFI")
    fallback_efi = esp / "EFI/BOOT/BOOTAA64.EFI"
    if os.path.lexists(fallback_efi):
        validate_efi_loader(_read_regular_bytes(fallback_efi), "EFI/BOOT/BOOTAA64.EFI")
    elif state.get("profile") == "standalone":
        raise ValueError("Standalone profile requires EFI/BOOT/BOOTAA64.EFI")

    # Validate Slot A, B, R payloads, 8.3 paths, and manifests.
    for slot in SLOTS:
        sdir = SLOT_DIRS[slot]
        slot_dir = _slot_dir(esp, slot)
        hashes = validate_slot_payloads(slot_dir, strict_mahua=strict_mahua)
        require(
            hashes == state["slots"][slot]["sha256"],
            f"Slot {slot} digest mismatch vs boot-state.json",
        )
        expected_manifest = _render_slot_manifest(hashes)
        actual_manifest = _read_regular_bytes(slot_dir / "SHA256.TXT")
        require(actual_manifest == expected_manifest, f"SGL/{sdir}/SHA256.TXT mismatch")
        for fname in (*SLOT_FILES, "SHA256.TXT"):
            _check_83_relpath(f"SGL/{sdir}/{fname}")

        bls = _parse_bls_entry(_read_regular_bytes(esp / ENTRIES_DIR_REL / SLOT_ENTRIES[slot]))
        require(bls.get("linux") == f"/SGL/{sdir}/SGL.EFI", f"BLS linux path mismatch for {slot}")
        require(bls.get("initrd") == f"/SGL/{sdir}/INITRD.GZ", f"BLS initrd path mismatch for {slot}")
        require(bls.get("devicetree") == f"/SGL/{sdir}/YOGA.DTB", f"BLS dtb path mismatch for {slot}")
        require(f"sgl.slot={slot}" in bls.get("options", "").split(), f"Missing sgl.slot={slot} in BLS")

    # Validate loader.conf, BOOT.CFG, and ABSTATE.BIN consistency.
    loader_raw = _read_regular_bytes(esp / LOADER_CONF_REL)
    require(b"\r" not in loader_raw, "CRLF forbidden in loader.conf")
    loader_cfg: dict[str, str] = {}
    for line in loader_raw.decode("ascii").splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        k, v = line.split(None, 1)
        loader_cfg[k.strip()] = v.strip()
    effective = _effective_boot_slot(state)
    expected_entry = SLOT_ENTRIES[effective]
    require(loader_cfg.get("default") == expected_entry, f"loader.conf default != {expected_entry}")
    require(loader_cfg.get("editor") == "no", "loader.conf must set editor no")

    boot_cfg_raw = _read_regular_bytes(esp / BOOT_CFG_REL)
    require(len(boot_cfg_raw) <= MAX_BOOT_CFG_BYTES, "BOOT.CFG exceeds 512 bytes")
    boot_cfg = _parse_kv_file(boot_cfg_raw)
    expected_cfg_slot = "RECOV" if effective == "R" else effective
    require(boot_cfg.get("active_slot") == expected_cfg_slot, "BOOT.CFG active_slot mismatch")
    require(
        boot_cfg.get("oneshot_slot") == ("B" if (state["pending_slot"] == "B" and state["try_count"] > 0) else "NONE"),
        "BOOT.CFG oneshot_slot mismatch",
    )
    require(
        boot_cfg.get("slot_b_tries") == str(state["try_count"] if (state["pending_slot"] == "B" and not state["boot_confirmed"]) else 0),
        "BOOT.CFG slot_b_tries mismatch",
    )

    abstate_raw = _read_regular_bytes(esp / ABSTATE_REL)
    require(abstate_raw == _render_abstate_bin(state), "SGL/ABSTATE.BIN mismatch or bad CRC-32")

    # Validate top-level SHA256.TXT.
    actual_top = _read_regular_bytes(esp / MANIFEST_REL)
    expected_top = _render_top_manifest(esp)
    require(actual_top == expected_top, "SGL/SHA256.TXT mismatch")
    for tracked in _tracked_esp_files(esp):
        rel = tracked.relative_to(esp).as_posix()
        if rel.startswith(("EFI/", "SGL/")):
            _check_83_relpath(rel)

    return {
        "ok": True,
        "esp": str(esp),
        "active_slot": state["active_slot"],
        "pending_slot": state["pending_slot"],
        "try_count": state["try_count"],
        "boot_confirmed": state["boot_confirmed"],
        "default_entry": expected_entry,
        "manifest_files": len(expected_top.decode("ascii").splitlines()),
    }


def _parse_kconfig_settings(raw: bytes) -> dict[str, str]:
    require(b"\r" not in raw, "CRLF forbidden in kernel config")
    settings: dict[str, str] = {}
    for line in raw.decode("utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("CONFIG_") and "=" in stripped:
            key, val = stripped.split("=", 1)
            settings[key] = val
        elif stripped.startswith("# CONFIG_") and stripped.endswith(" is not set"):
            key = stripped[2:-len(" is not set")]
            settings[key] = "n"
    return settings


def kconfig_check(config_path: Path, *, allow_forced_legacy_paths: bool = True) -> dict[str, Any]:
    """Verify kernel config/fragment satisfies kernel/boot-guard.txt and QCOM_WDT invariants."""
    raw = _read_regular_bytes(config_path)
    cfg = _parse_kconfig_settings(raw)

    require("m" not in cfg.values(), "Loadable modules (=m) are forbidden")
    for sym in ("CONFIG_WATCHDOG", "CONFIG_WATCHDOG_CORE", "CONFIG_QCOM_WDT", "CONFIG_PSTORE", "CONFIG_PSTORE_RAM"):
        require(cfg.get(sym) == "y", f"Missing required built-in {sym}=y")
    for off in ("CONFIG_MODULES", "CONFIG_EFIVAR_FS", "CONFIG_PSTORE_EFI"):
        require(cfg.get(off, "n") == "n", f"Forbidden kernel option {off}={cfg.get(off)}")

    raw_panic = cfg.get("CONFIG_PANIC_TIMEOUT", "")
    require(raw_panic.isdigit(), f"Missing or non-numeric CONFIG_PANIC_TIMEOUT: {raw_panic!r}")
    panic_sec = int(raw_panic)
    require(1 <= panic_sec <= QCOM_WDT_MAX_SEC, f"CONFIG_PANIC_TIMEOUT must be 1..{QCOM_WDT_MAX_SEC} (got {panic_sec})")

    cmdline_forced = cfg.get("CONFIG_CMDLINE_FORCE") == "y"
    cmdline = cfg.get("CONFIG_CMDLINE", "").strip('"')
    tokens = cmdline.split()
    panic_tokens = [tok for tok in tokens if tok.startswith("panic=")]
    if cmdline_forced:
        require("panic=0" not in panic_tokens, "CONFIG_CMDLINE_FORCE=y with panic=0 disables CONFIG_PANIC_TIMEOUT")
        for tok in panic_tokens:
            val = tok.split("=", 1)[1]
            require(
                val.isdigit() and 1 <= int(val) <= QCOM_WDT_MAX_SEC,
                f"Forced cmdline panic timeout out of range (1..{QCOM_WDT_MAX_SEC}): {tok}",
            )
    if not allow_forced_legacy_paths and cmdline_forced:
        legacy_tokens = [tok for tok in tokens if tok in ("dtb=/YOGA.DTB", "initrd=/INITRD.GZ")]
        require(not legacy_tokens, f"Forced cmdline pins legacy root paths {legacy_tokens}")

    return {
        "ok": True,
        "config": str(config_path),
        "panic_timeout": panic_sec,
        "cmdline_forced": cmdline_forced,
        "nowayout": cfg.get("CONFIG_WATCHDOG_NOWAYOUT") == "y",
        "cmdline": cmdline,
    }


def kconfig_apply(
    input_path: Path,
    output_path: Path,
    *,
    panic_timeout: int = 15,
    nowayout: bool = False,
    clear_legacy_boot_args: bool = False,
) -> dict[str, Any]:
    """Produce a boot-guarded kernel config/fragment without mutating the baseline input."""
    require(1 <= panic_timeout <= QCOM_WDT_MAX_SEC, f"panic-timeout must be 1..{QCOM_WDT_MAX_SEC}")
    _ensure_safe_path(input_path, must_exist=True)
    _ensure_safe_path(output_path, must_exist=False, allow_existing=True)
    require(
        input_path.resolve() != output_path.resolve(),
        "Refusing in-place overwrite; pass a distinct --output path",
    )

    raw = _read_regular_bytes(input_path)
    require(b"\r" not in raw, "CRLF forbidden in kernel config")
    lines = raw.decode("utf-8").splitlines()

    desired: dict[str, str] = {
        "CONFIG_WATCHDOG": "CONFIG_WATCHDOG=y",
        "CONFIG_WATCHDOG_CORE": "CONFIG_WATCHDOG_CORE=y",
        "CONFIG_QCOM_WDT": "CONFIG_QCOM_WDT=y",
        "CONFIG_PSTORE": "CONFIG_PSTORE=y",
        "CONFIG_PSTORE_RAM": "CONFIG_PSTORE_RAM=y",
        "CONFIG_PANIC_TIMEOUT": f"CONFIG_PANIC_TIMEOUT={panic_timeout}",
        "CONFIG_WATCHDOG_NOWAYOUT": "CONFIG_WATCHDOG_NOWAYOUT=y" if nowayout else "# CONFIG_WATCHDOG_NOWAYOUT is not set",
        "CONFIG_MODULES": "# CONFIG_MODULES is not set",
        "CONFIG_EFIVAR_FS": "# CONFIG_EFIVAR_FS is not set",
        "CONFIG_PSTORE_EFI": "# CONFIG_PSTORE_EFI is not set",
    }

    seen: set[str] = set()
    out_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        key = None
        if stripped.startswith("CONFIG_") and "=" in stripped:
            key = stripped.split("=", 1)[0]
        elif stripped.startswith("# CONFIG_") and stripped.endswith(" is not set"):
            key = stripped[2:-len(" is not set")]

        if key == "CONFIG_CMDLINE":
            val = stripped.split("=", 1)[1].strip('"')
            toks = [tok for tok in val.split() if not tok.startswith("panic=")]
            if clear_legacy_boot_args:
                toks = [tok for tok in toks if tok not in ("dtb=/YOGA.DTB", "initrd=/INITRD.GZ")]
            toks.append(f"panic={panic_timeout}")
            out_lines.append('CONFIG_CMDLINE="' + " ".join(toks) + '"')
            seen.add(key)
        elif key in desired:
            out_lines.append(desired[key])
            seen.add(key)
        else:
            out_lines.append(line)

    for key, rendered in desired.items():
        if key not in seen:
            out_lines.append(rendered)

    _atomic_write_bytes(output_path, ("\n".join(out_lines) + "\n").encode("utf-8"))
    return kconfig_check(output_path, allow_forced_legacy_paths=not clear_legacy_boot_args)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_stage = sub.add_parser("stage", help="Stage a brand-new A/B + Recovery ESP tree")
    p_stage.add_argument("output", type=Path, help="New staging directory (must not exist)")
    p_stage.add_argument("--loader", required=True, type=Path, help="ARM64 UEFI loader (BOOTAA64.EFI)")
    p_stage.add_argument("--kernel", required=True, type=Path, help="Slot A known-good kernel (SGL.EFI)")
    p_stage.add_argument("--dtb", required=True, type=Path, help="Slot A known-good DTB (YOGA.DTB)")
    p_stage.add_argument("--initrd", required=True, type=Path, help="Slot A known-good initrd (INITRD.GZ)")
    p_stage.add_argument("--slot-b-kernel", type=Path, default=None)
    p_stage.add_argument("--slot-b-dtb", type=Path, default=None)
    p_stage.add_argument("--slot-b-initrd", type=Path, default=None)
    p_stage.add_argument("--slot-r-kernel", type=Path, default=None)
    p_stage.add_argument("--slot-r-dtb", type=Path, default=None)
    p_stage.add_argument("--slot-r-initrd", type=Path, default=None)
    p_stage.add_argument("--profile", choices=PROFILES, default="standalone")
    p_stage.add_argument("--tries", type=int, default=DEFAULT_MAX_TRIES)
    p_stage.add_argument("--wdt-timeout", type=int, default=DEFAULT_WDT_SEC)
    p_stage.add_argument("--cmdline", default=BASE_CMDLINE)
    p_stage.add_argument("--strict-mahua", action="store_true")

    p_stage_b = sub.add_parser("stage-b", help="Stage/arm Slot B candidate for next boot")
    p_stage_b.add_argument("esp", type=Path, help="Existing staged ESP directory")
    p_stage_b.add_argument("--kernel", type=Path, default=None)
    p_stage_b.add_argument("--dtb", type=Path, default=None)
    p_stage_b.add_argument("--initrd", type=Path, default=None)
    p_stage_b.add_argument("--tries", type=int, default=DEFAULT_MAX_TRIES)
    p_stage_b.add_argument("--strict-mahua", action="store_true")

    p_dec = sub.add_parser("decrement-try", help="Decrement Slot B try counter or auto-rollback")
    p_dec.add_argument("esp", type=Path, help="Existing staged ESP directory")
    p_dec.add_argument("--strict-mahua", action="store_true")

    p_promote = sub.add_parser("promote", help="Promote confirmed Slot B into known-good Slot A")
    p_promote.add_argument("esp", type=Path, help="Existing staged ESP directory")
    p_promote.add_argument("--strict-mahua", action="store_true")

    p_rb = sub.add_parser("rollback", help="Roll back boot target to Slot A (or Slot R)")
    p_rb.add_argument("esp", type=Path, help="Existing staged ESP directory")
    p_rb.add_argument("--reason", default="manual")
    p_rb.add_argument("--to-recovery", action="store_true")
    p_rb.add_argument("--strict-mahua", action="store_true")

    p_verify = sub.add_parser("verify", help="Read-only verification of staged ESP tree")
    p_verify.add_argument("esp", type=Path, help="Existing staged ESP directory")
    p_verify.add_argument("--strict-mahua", action="store_true")

    p_kc_check = sub.add_parser("kconfig-check", help="Verify boot-guard kconfig policy")
    p_kc_check.add_argument("config", type=Path, help="Kernel .config or fragment file")
    p_kc_check.add_argument("--disallow-legacy-cmdline-paths", action="store_true")

    p_kc_apply = sub.add_parser("kconfig-apply", help="Apply boot-guard kconfig policy to a new config file")
    p_kc_apply.add_argument("input", type=Path, help="Input kernel .config or fragment (e.g. kernel/yoga83qr.cfg)")
    p_kc_apply.add_argument("--output", required=True, type=Path, help="Output boot-guarded config path")
    p_kc_apply.add_argument("--panic-timeout", type=int, default=15)
    p_kc_apply.add_argument("--nowayout", action="store_true")
    p_kc_apply.add_argument("--clear-legacy-boot-args", action="store_true")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "stage":
        result = stage_esp(
            args.output,
            loader_efi=args.loader,
            slot_a_kernel=args.kernel,
            slot_a_dtb=args.dtb,
            slot_a_initrd=args.initrd,
            slot_b_kernel=args.slot_b_kernel,
            slot_b_dtb=args.slot_b_dtb,
            slot_b_initrd=args.slot_b_initrd,
            slot_r_kernel=args.slot_r_kernel,
            slot_r_dtb=args.slot_r_dtb,
            slot_r_initrd=args.slot_r_initrd,
            profile=args.profile,
            max_tries=args.tries,
            wdt_timeout_sec=args.wdt_timeout,
            cmdline=args.cmdline,
            strict_mahua=args.strict_mahua,
        )
    elif args.command == "stage-b":
        result = stage_b(
            args.esp,
            kernel=args.kernel,
            dtb=args.dtb,
            initrd=args.initrd,
            tries=args.tries,
            strict_mahua=args.strict_mahua,
        )
    elif args.command == "decrement-try":
        result = decrement_try(args.esp, strict_mahua=args.strict_mahua)
    elif args.command == "promote":
        result = promote(args.esp, strict_mahua=args.strict_mahua)
    elif args.command == "rollback":
        result = rollback(
            args.esp,
            reason=args.reason,
            to_recovery=args.to_recovery,
            strict_mahua=args.strict_mahua,
        )
    elif args.command == "verify":
        result = verify_esp(args.esp, strict_mahua=args.strict_mahua)
    elif args.command == "kconfig-check":
        result = kconfig_check(
            args.config,
            allow_forced_legacy_paths=not args.disallow_legacy_cmdline_paths,
        )
    elif args.command == "kconfig-apply":
        result = kconfig_apply(
            args.input,
            args.output,
            panic_timeout=args.panic_timeout,
            nowayout=args.nowayout,
            clear_legacy_boot_args=args.clear_legacy_boot_args,
        )
    else:
        raise ValueError(f"Unknown command: {args.command}")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, json.JSONDecodeError, struct.error) as exc:
        sys.exit(f"ab-efi-layout: {exc}")
