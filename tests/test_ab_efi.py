"""Unit tests for Dual-Slot A/B + Recovery ESP layout and QCOM_WDT boot guard.

All tests run exclusively inside TemporaryDirectory() sandboxes using synthetic
PE32+, FDT, gzip initrd, and mock /proc/mounts / watchdog fixtures. No real
ESP, block devices, UEFI firmware, or QEMU processes are touched.
"""
from __future__ import annotations

import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from zlib import crc32


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
BOOT_GUARD = ROOT / "host" / "boot-guard"
AB_HEADER = ROOT / "efi" / "ab-boot.h"
LAYOUT_PATH = SCRIPTS / "ab-efi-layout.py"
layout = runpy.run_path(str(LAYOUT_PATH))


def make_pe32plus_efi(*, linux_stub: bool = False, tag: bytes = b"TEST") -> bytes:
    """Build a minimal valid ARM64 PE32+ EFI image or Linux EFI stub."""
    pe_off = 0x80
    sec_off = pe_off + 24 + 0x70  # COFF(24) + PE32+ optional header(112)
    code_rva = 0x200
    code_raw = 0x200
    code_size = 0x200
    total_size = code_raw + code_size

    buf = bytearray(total_size)
    buf[0:2] = b"MZ"
    if linux_stub:
        buf[56:60] = b"ARM\x64"
    struct.pack_into("<I", buf, 60, pe_off)

    # PE signature + ARM64 machine (0xaa64) + 1 section + optional header size 0x70
    buf[pe_off:pe_off + 6] = b"PE\0\0\x64\xaa"
    struct.pack_into("<H", buf, pe_off + 6, 1)
    struct.pack_into("<H", buf, pe_off + 20, 0x70)

    # Optional header: PE32+ (0x020b), AddressOfEntryPoint inside .text, EFI App (10)
    opt = pe_off + 24
    struct.pack_into("<H", buf, opt, 0x020B)
    struct.pack_into("<I", buf, opt + 16, code_rva + 0x10)
    struct.pack_into("<H", buf, opt + 68, 0x000A)

    # Section header (.text, executable 0x20000000)
    buf[sec_off:sec_off + 8] = b".text\0\0\0"
    struct.pack_into("<III", buf, sec_off + 8, code_size, code_rva, code_size)
    struct.pack_into("<I", buf, sec_off + 20, code_raw)
    struct.pack_into("<I", buf, sec_off + 36, 0x60000020)

    # Unique tag bytes inside .text so distinct candidate builds have distinct SHA-256
    buf[code_raw:code_raw + len(tag)] = tag
    return bytes(buf)


def make_initrd(payload: bytes = b"sgl-initrd") -> bytes:
    """Build a deterministic gzip-compressed initramfs blob."""
    return gzip.compress(payload, mtime=0)


class _FdtBuilder:
    """Minimal flattened device tree (DTB) encoder for unit tests."""

    def __init__(self) -> None:
        self.struct_buf = bytearray()
        self.strings_buf = bytearray()
        self.string_offsets: dict[str, int] = {}

    def _str_off(self, name: str) -> int:
        if name not in self.string_offsets:
            self.string_offsets[name] = len(self.strings_buf)
            self.strings_buf.extend(name.encode("ascii") + b"\0")
        return self.string_offsets[name]

    def begin_node(self, name: str) -> None:
        self.struct_buf.extend(struct.pack(">I", 1))
        raw = name.encode("ascii") + b"\0"
        self.struct_buf.extend(raw)
        pad = (-len(raw)) % 4
        self.struct_buf.extend(b"\0" * pad)

    def end_node(self) -> None:
        self.struct_buf.extend(struct.pack(">I", 2))

    def prop(self, name: str, data: bytes) -> None:
        off = self._str_off(name)
        self.struct_buf.extend(struct.pack(">III", 3, len(data), off))
        self.struct_buf.extend(data)
        pad = (-len(data)) % 4
        self.struct_buf.extend(b"\0" * pad)

    def prop_u32(self, name: str, *values: int) -> None:
        self.prop(name, struct.pack(f">{len(values)}I", *values))

    def finish(self) -> bytes:
        self.struct_buf.extend(struct.pack(">I", 9))
        hdr_size = 40
        off_dt_struct = hdr_size
        off_dt_strings = off_dt_struct + len(self.struct_buf)
        totalsize = off_dt_strings + len(self.strings_buf)
        header = struct.pack(
            ">10I",
            0xD00DFEED,
            totalsize,
            off_dt_struct,
            off_dt_strings,
            hdr_size,
            0,
            17,
            16,
            len(self.strings_buf),
            len(self.struct_buf),
        )
        return header + bytes(self.struct_buf) + bytes(self.strings_buf)


def make_mahua_dtb(
    *,
    thermal_crit_mc: int = 115000,
    include_ec_gpio: bool = True,
    include_phantom_pmic: bool = False,
    tag: bytes = b"v1",
) -> bytes:
    """Build a minimal valid Yoga 83QR / Mahua 12-core DTB matching validate_dtb()."""
    fdt = _FdtBuilder()
    fdt.begin_node("")
    fdt.prop("compatible", b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0")
    fdt.prop("sgl-test-tag", tag + b"\0")

    fdt.begin_node("cpus")
    phandle = 1
    cpu_phandles: dict[tuple[int, int], int] = {}
    for cluster in range(2):
        for core in range(6):
            mpidr = (cluster << 16) | (core << 8)
            fdt.begin_node(f"cpu@{mpidr:x}")
            fdt.prop_u32("reg", 0, mpidr)
            fdt.prop_u32("phandle", phandle)
            cpu_phandles[(cluster, core)] = phandle
            phandle += 1
            fdt.end_node()
    fdt.begin_node("cpu-map")
    for cluster in range(2):
        fdt.begin_node(f"cluster{cluster}")
        for core in range(6):
            fdt.begin_node(f"core{core}")
            fdt.prop_u32("cpu", cpu_phandles[(cluster, core)])
            fdt.end_node()
        fdt.end_node()
    fdt.end_node()
    fdt.end_node()  # /cpus

    fdt.begin_node("soc@0")
    fdt.begin_node("pinctrl@f100000")
    ranges = [4, 4, 10, 2, 44, 4]
    if include_ec_gpio:
        ranges.extend([65, 1])
    fdt.prop_u32("gpio-reserved-ranges", *ranges)
    fdt.end_node()

    fdt.begin_node("thermal-zones")
    fdt.begin_node("tsens0")
    fdt.begin_node("trips")
    fdt.begin_node("crit")
    fdt.prop("type", b"critical\0")
    fdt.prop_u32("temperature", thermal_crit_mc)
    fdt.end_node()
    fdt.end_node()
    fdt.end_node()
    fdt.end_node()

    if include_phantom_pmic:
        fdt.begin_node("arbiter@c400000")
        fdt.begin_node("spmi@c426000")
        fdt.begin_node("pmic@3")
        fdt.end_node()
        fdt.end_node()
        fdt.end_node()

    fdt.end_node()  # /soc@0
    fdt.end_node()  # /
    return fdt.finish()


def parse_abstate_bin(raw: bytes) -> dict[str, object]:
    """Decode the 512-byte sgl_ab_state_t binary defined in efi/ab-boot.h."""
    if len(raw) != 512:
        raise AssertionError(f"Expected 512 bytes, got {len(raw)}")
    magic, version, struct_size, seq, active, last_boot, oneshot, boot_mode = struct.unpack_from(
        "<IHHIBBBB", raw, 0
    )
    slots = []
    for i in range(3):
        prio, tries, ok, attempts, last_err, hash_prefix = struct.unpack_from(
            "<BBBBI8s", raw, 16 + i * 16
        )
        slots.append(
            {
                "priority": prio,
                "tries_remaining": tries,
                "successful": ok,
                "boot_attempts": attempts,
                "last_error": last_err,
                "hash_prefix": hash_prefix.hex(),
            }
        )
    wdt_sec, menu_sec, flags, rollback_count = struct.unpack_from("<HHII", raw, 64)
    (stored_crc,) = struct.unpack_from("<I", raw, 508)
    calc_crc = crc32(raw[:508]) & 0xFFFFFFFF
    return {
        "magic": magic,
        "version": version,
        "struct_size": struct_size,
        "seq": seq,
        "active_slot": active,
        "last_boot_slot": last_boot,
        "oneshot_slot": oneshot,
        "boot_mode": boot_mode,
        "slots": slots,
        "wdt_timeout_sec": wdt_sec,
        "menu_timeout_sec": menu_sec,
        "flags": flags,
        "rollback_count": rollback_count,
        "stored_crc": stored_crc,
        "calc_crc": calc_crc,
    }


class AbEfiLayoutTests(unittest.TestCase):
    """Test full A/B + Recovery state transitions and tamper rejection."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.inputs = self.tmp / "inputs"
        self.inputs.mkdir()

        self.loader = self.inputs / "BOOTAA64.EFI"
        self.loader.write_bytes(make_pe32plus_efi(linux_stub=False, tag=b"ABLOADER"))

        self.a_kernel = self.inputs / "A_SGL.EFI"
        self.a_dtb = self.inputs / "A_YOGA.DTB"
        self.a_initrd = self.inputs / "A_INITRD.GZ"
        self.a_kernel.write_bytes(make_pe32plus_efi(linux_stub=True, tag=b"KERNEL_A"))
        self.a_dtb.write_bytes(make_mahua_dtb(tag=b"DTB_A"))
        self.a_initrd.write_bytes(make_initrd(b"initrd-a"))

        self.b_kernel = self.inputs / "B_SGL.EFI"
        self.b_dtb = self.inputs / "B_YOGA.DTB"
        self.b_initrd = self.inputs / "B_INITRD.GZ"
        self.b_kernel.write_bytes(make_pe32plus_efi(linux_stub=True, tag=b"KERNEL_B"))
        self.b_dtb.write_bytes(make_mahua_dtb(tag=b"DTB_B"))
        self.b_initrd.write_bytes(make_initrd(b"initrd-b"))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _stage_default(self, name: str = "esp", *, profile: str = "standalone") -> Path:
        esp = self.tmp / name
        res = layout["stage_esp"](
            esp,
            loader_efi=self.loader,
            slot_a_kernel=self.a_kernel,
            slot_a_dtb=self.a_dtb,
            slot_a_initrd=self.a_initrd,
            profile=profile,
            strict_mahua=True,
        )
        self.assertTrue(res["ok"])
        return esp

    def test_stage_profiles_and_abstate_binary_contract(self):
        esp_std = self._stage_default("esp_std", profile="standalone")
        self.assertTrue((esp_std / "EFI/BOOT/BOOTAA64.EFI").is_file())
        self.assertTrue((esp_std / "EFI/SGL83QR/BOOTAA64.EFI").is_file())
        self.assertFalse((esp_std / "EFI/Microsoft").exists())

        esp_dual = self._stage_default("esp_dual", profile="dual-boot")
        self.assertTrue((esp_dual / "EFI/SGL83QR/BOOTAA64.EFI").is_file())
        self.assertFalse((esp_dual / "EFI/BOOT/BOOTAA64.EFI").exists())

        ab = parse_abstate_bin((esp_std / "SGL/ABSTATE.BIN").read_bytes())
        self.assertEqual(ab["magic"], 0x414C4753)
        self.assertEqual(ab["version"], 1)
        self.assertEqual(ab["struct_size"], 512)
        self.assertEqual(ab["stored_crc"], ab["calc_crc"])
        self.assertEqual(ab["active_slot"], 0)
        self.assertEqual(ab["oneshot_slot"], 0xFF)
        self.assertLessEqual(ab["wdt_timeout_sec"], 32)
        self.assertEqual(ab["slots"][0]["priority"], 15)
        self.assertEqual(ab["slots"][0]["successful"], 1)
        self.assertEqual(ab["slots"][2]["priority"], 1)
        self.assertEqual(ab["slots"][2]["successful"], 1)
        a_prefix = sha256(self.a_kernel.read_bytes()).hexdigest()[:16]
        self.assertEqual(ab["slots"][0]["hash_prefix"], a_prefix)
        self.assertLessEqual(len((esp_std / "SGL/BOOT.CFG").read_bytes()), 512)

    def test_stage_b_tries_decrement_and_auto_rollback_to_a(self):
        esp = self._stage_default()
        staged = layout["stage_b"](
            esp,
            kernel=self.b_kernel,
            dtb=self.b_dtb,
            initrd=self.b_initrd,
            tries=2,
            strict_mahua=True,
        )
        self.assertEqual(staged["active_slot"], "A")
        self.assertEqual(staged["pending_slot"], "B")
        self.assertEqual(staged["try_count"], 2)
        self.assertFalse(staged["boot_confirmed"])
        self.assertIn("default sgl-slot-b.conf", (esp / "loader/loader.conf").read_text())

        ab = parse_abstate_bin((esp / "SGL/ABSTATE.BIN").read_bytes())
        self.assertEqual(ab["oneshot_slot"], 1)
        self.assertEqual(ab["slots"][0]["priority"], 10)
        self.assertEqual(ab["slots"][1]["priority"], 15)
        self.assertEqual(ab["slots"][1]["tries_remaining"], 2)
        self.assertEqual(ab["slots"][1]["successful"], 0)
        self.assertEqual(ab["stored_crc"], ab["calc_crc"])

        # Boot attempt 1 & 2 fail before host confirmation -> tries decrement 2 -> 1 -> 0
        s1 = layout["decrement_try"](esp, strict_mahua=True)
        self.assertEqual(s1["selected_slot"], "B")
        self.assertEqual(s1["try_count"], 1)

        s2 = layout["decrement_try"](esp, strict_mahua=True)
        self.assertEqual(s2["selected_slot"], "B")
        self.assertEqual(s2["try_count"], 0)

        # Next boot sees tries_remaining == 0 and rolls back automatically to Slot A
        s3 = layout["decrement_try"](esp, strict_mahua=True)
        self.assertEqual(s3["selected_slot"], "A")
        self.assertEqual(s3["active_slot"], "A")
        self.assertIsNone(s3["pending_slot"])
        self.assertEqual(s3["try_count"], 0)
        self.assertTrue(s3["boot_confirmed"])
        self.assertEqual(s3["rollback_count"], 1)
        self.assertEqual(s3["rollback_reason"], "tries-exhausted")
        self.assertEqual(s3["slots"]["B"]["status"], "failed")
        self.assertIn("default sgl-slot-a.conf", (esp / "loader/loader.conf").read_text())

        verified = layout["verify_esp"](esp, strict_mahua=True)
        self.assertEqual(verified["active_slot"], "A")
        self.assertEqual(verified["default_entry"], "sgl-slot-a.conf")

    def test_stage_b_confirm_and_promote_b_to_a(self):
        esp = self._stage_default()
        b_k_sha = sha256(self.b_kernel.read_bytes()).hexdigest()
        b_d_sha = sha256(self.b_dtb.read_bytes()).hexdigest()
        b_i_sha = sha256(self.b_initrd.read_bytes()).hexdigest()

        layout["stage_b"](
            esp,
            kernel=self.b_kernel,
            dtb=self.b_dtb,
            initrd=self.b_initrd,
            tries=3,
            strict_mahua=True,
        )
        attempt = layout["decrement_try"](esp, strict_mahua=True)
        self.assertEqual(attempt["selected_slot"], "B")
        self.assertEqual(attempt["try_count"], 2)

        # Promote verified Slot B candidate into known-good Slot A
        promoted = layout["promote"](esp, strict_mahua=True)
        self.assertEqual(promoted["active_slot"], "A")
        self.assertIsNone(promoted["pending_slot"])
        self.assertEqual(promoted["try_count"], 0)
        self.assertTrue(promoted["boot_confirmed"])
        self.assertEqual(promoted["slots"]["A"]["status"], "good")
        self.assertEqual(promoted["slots"]["B"]["status"], "promoted")
        self.assertEqual(promoted["slots"]["A"]["sha256"]["SGL.EFI"], b_k_sha)
        self.assertEqual(promoted["slots"]["A"]["sha256"]["YOGA.DTB"], b_d_sha)
        self.assertEqual(promoted["slots"]["A"]["sha256"]["INITRD.GZ"], b_i_sha)
        self.assertEqual((esp / "SGL/A/SGL.EFI").read_bytes(), self.b_kernel.read_bytes())

        ab = parse_abstate_bin((esp / "SGL/ABSTATE.BIN").read_bytes())
        self.assertEqual(ab["active_slot"], 0)
        self.assertEqual(ab["oneshot_slot"], 0xFF)
        self.assertEqual(ab["slots"][0]["successful"], 1)
        self.assertEqual(ab["slots"][0]["hash_prefix"], b_k_sha[:16])
        self.assertEqual(ab["slots"][1]["successful"], 1)
        self.assertEqual(ab["stored_crc"], ab["calc_crc"])

        verified = layout["verify_esp"](esp, strict_mahua=True)
        self.assertEqual(verified["active_slot"], "A")

    def test_manual_rollback_to_recovery(self):
        esp = self._stage_default()
        rb = layout["rollback"](esp, reason="test-recovery", to_recovery=True, strict_mahua=True)
        self.assertEqual(rb["active_slot"], "R")
        self.assertEqual(rb["rollback_count"], 1)
        self.assertIn("default sgl-recovery.conf", (esp / "loader/loader.conf").read_text())
        self.assertIn("active_slot=RECOV", (esp / "SGL/BOOT.CFG").read_text())
        ab = parse_abstate_bin((esp / "SGL/ABSTATE.BIN").read_bytes())
        self.assertEqual(ab["active_slot"], 2)
        self.assertEqual(ab["boot_mode"], 1)
        self.assertTrue(layout["verify_esp"](esp, strict_mahua=True)["ok"])

    def test_sha256_and_tamper_rejection(self):
        # 1. Tampered payload in Slot A fails verify_esp, stage_b, and rollback
        esp = self._stage_default("tamper_a")
        (esp / "SGL/A/SGL.EFI").write_bytes(make_pe32plus_efi(linux_stub=True, tag=b"EVIL_A"))
        with self.assertRaisesRegex(ValueError, "digest mismatch|checksum"):
            layout["verify_esp"](esp, strict_mahua=True)
        with self.assertRaisesRegex(ValueError, "Slot A integrity"):
            layout["stage_b"](esp, strict_mahua=True)
        with self.assertRaisesRegex(ValueError, "integrity"):
            layout["rollback"](esp, strict_mahua=True)

        # 2. Tampered Slot B payload during trial forces integrity-error rollback & blocks promote
        esp_b = self._stage_default("tamper_b")
        layout["stage_b"](
            esp_b,
            kernel=self.b_kernel,
            dtb=self.b_dtb,
            initrd=self.b_initrd,
            tries=3,
            strict_mahua=True,
        )
        (esp_b / "SGL/B/INITRD.GZ").write_bytes(make_initrd(b"tampered-initrd"))
        with self.assertRaisesRegex(ValueError, "integrity|digest"):
            layout["promote"](esp_b, strict_mahua=True)
        rolled = layout["decrement_try"](esp_b, strict_mahua=True)
        self.assertEqual(rolled["selected_slot"], "A")
        self.assertEqual(rolled["rollback_reason"], "integrity-error")

        # 3. Corrupted ABSTATE.BIN CRC-32 is rejected
        esp_crc = self._stage_default("tamper_crc")
        ab_raw = bytearray((esp_crc / "SGL/ABSTATE.BIN").read_bytes())
        ab_raw[12] ^= 0x01
        (esp_crc / "SGL/ABSTATE.BIN").write_bytes(bytes(ab_raw))
        with self.assertRaisesRegex(ValueError, "ABSTATE.BIN"):
            layout["verify_esp"](esp_crc, strict_mahua=True)

        # 4. Tampered SGL/SHA256.TXT, BOOT.CFG, and loader.conf are rejected
        esp_meta = self._stage_default("tamper_meta")
        orig_boot_cfg = (esp_meta / "SGL/BOOT.CFG").read_text()
        (esp_meta / "SGL/BOOT.CFG").write_text(orig_boot_cfg.replace("active_slot=A", "active_slot=B"))
        with self.assertRaisesRegex(ValueError, "BOOT.CFG"):
            layout["verify_esp"](esp_meta, strict_mahua=True)
        (esp_meta / "SGL/BOOT.CFG").write_text(orig_boot_cfg)

        orig_loader = (esp_meta / "loader/loader.conf").read_text()
        (esp_meta / "loader/loader.conf").write_text(orig_loader.replace("editor no", "editor yes"))
        with self.assertRaisesRegex(ValueError, "editor no"):
            layout["verify_esp"](esp_meta, strict_mahua=True)
        (esp_meta / "loader/loader.conf").write_text(orig_loader)

        (esp_meta / "SGL/SHA256.TXT").write_text("0" * 64 + "  SGL/A/SGL.EFI\n")
        with self.assertRaisesRegex(ValueError, "SGL/SHA256.TXT"):
            layout["verify_esp"](esp_meta, strict_mahua=True)

    def test_hardware_invariants_and_path_safety(self):
        # Thermal trip above 115000 mC rejected
        hot_dtb = make_mahua_dtb(thermal_crit_mc=120000)
        with self.assertRaisesRegex(ValueError, "thermal trip"):
            layout["validate_dtb"](hot_dtb, strict_mahua=True)

        # Missing TLMM GPIO 65 EC reset reservation rejected
        no_ec_dtb = make_mahua_dtb(include_ec_gpio=False)
        with self.assertRaisesRegex(ValueError, "EC reset GPIO"):
            layout["validate_dtb"](no_ec_dtb, strict_mahua=True)

        # Phantom cluster 2 PMIC rejected
        phantom_dtb = make_mahua_dtb(include_phantom_pmic=True)
        with self.assertRaisesRegex(ValueError, "phantom cluster2"):
            layout["validate_dtb"](phantom_dtb, strict_mahua=True)

        # Dual-enabled shared-address GENI siblings rejected; disabled sibling accepted
        fdt_dual = _FdtBuilder()
        fdt_dual.begin_node("")
        fdt_dual.begin_node("soc@0")
        fdt_dual.begin_node("i2c@980000")
        fdt_dual.prop_u32("reg", 0, 0x980000, 0, 0x4000)
        fdt_dual.prop("status", b"okay\0")
        fdt_dual.end_node()
        fdt_dual.begin_node("spi@980000")
        fdt_dual.prop_u32("reg", 0, 0x980000, 0, 0x4000)
        fdt_dual.prop("status", b"okay\0")
        fdt_dual.end_node()
        fdt_dual.end_node()
        fdt_dual.end_node()
        with self.assertRaisesRegex(ValueError, "dual-enabled shared-address"):
            layout["validate_dtb"](fdt_dual.finish())

        # Unsafe or inverted regulator voltages rejected
        fdt_reg = _FdtBuilder()
        fdt_reg.begin_node("")
        fdt_reg.begin_node("vreg")
        fdt_reg.prop_u32("regulator-min-microvolt", 3300000)
        fdt_reg.prop_u32("regulator-max-microvolt", 1800000)
        fdt_reg.end_node()
        fdt_reg.end_node()
        with self.assertRaisesRegex(ValueError, "inverted regulator voltage"):
            layout["validate_dtb"](fdt_reg.finish())

        fdt_high_v = _FdtBuilder()
        fdt_high_v.begin_node("")
        fdt_high_v.begin_node("vreg")
        fdt_high_v.prop_u32("regulator-min-microvolt", 6000000)
        fdt_high_v.end_node()
        fdt_high_v.end_node()
        with self.assertRaisesRegex(ValueError, "unsafe regulator voltage"):
            layout["validate_dtb"](fdt_high_v.finish())

        # Refuses /dev/*, existing output, wdt > 32s, tries > 7, and symlinks
        for bad_dev in (Path("/dev/null"), Path("/dev/../dev/null")):
            with self.assertRaisesRegex(ValueError, "device path"):
                layout["stage_esp"](
                    bad_dev,
                    loader_efi=self.loader,
                    slot_a_kernel=self.a_kernel,
                    slot_a_dtb=self.a_dtb,
                    slot_a_initrd=self.a_initrd,
                )
        esp = self._stage_default("existing")
        with self.assertRaisesRegex(ValueError, "already exists"):
            layout["stage_esp"](
                esp,
                loader_efi=self.loader,
                slot_a_kernel=self.a_kernel,
                slot_a_dtb=self.a_dtb,
                slot_a_initrd=self.a_initrd,
            )
        with self.assertRaisesRegex(ValueError, "wdt-timeout"):
            layout["stage_esp"](
                self.tmp / "bad_wdt",
                loader_efi=self.loader,
                slot_a_kernel=self.a_kernel,
                slot_a_dtb=self.a_dtb,
                slot_a_initrd=self.a_initrd,
                wdt_timeout_sec=33,
            )
        with self.assertRaisesRegex(ValueError, "tries"):
            layout["stage_b"](esp, tries=8)

        if hasattr(os, "symlink"):
            link = esp / "SGL/A/SGL.EFI"
            link.unlink()
            os.symlink(self.a_kernel, link)
            with self.assertRaisesRegex(ValueError, "[Ss]ymlink"):
                layout["verify_esp"](esp)

    def test_cli_round_trip(self):
        esp = self.tmp / "cli_esp"
        def run_cli(*args: str) -> dict[str, object]:
            proc = subprocess.run(
                [sys.executable, str(LAYOUT_PATH), *args],
                check=True,
                text=True,
                capture_output=True,
            )
            return json.loads(proc.stdout)

        r0 = run_cli(
            "stage", str(esp),
            "--loader", str(self.loader),
            "--kernel", str(self.a_kernel),
            "--dtb", str(self.a_dtb),
            "--initrd", str(self.a_initrd),
            "--strict-mahua",
        )
        self.assertTrue(r0["ok"])

        r1 = run_cli(
            "stage-b", str(esp),
            "--kernel", str(self.b_kernel),
            "--dtb", str(self.b_dtb),
            "--initrd", str(self.b_initrd),
            "--tries", "1",
            "--strict-mahua",
        )
        self.assertEqual(r1["pending_slot"], "B")

        r2 = run_cli("decrement-try", str(esp), "--strict-mahua")
        self.assertEqual(r2["selected_slot"], "B")
        self.assertEqual(r2["try_count"], 0)

        r3 = run_cli("promote", str(esp), "--strict-mahua")
        self.assertEqual(r3["active_slot"], "A")
        self.assertEqual(r3["slots"]["B"]["status"], "promoted")

        r4 = run_cli("verify", str(esp), "--strict-mahua")
        self.assertTrue(r4["ok"])

    def test_kconfig_apply_and_check(self):
        base_cfg = ROOT / "kernel/yoga83qr.cfg"
        # Baseline yoga83qr.cfg uses panic=0 with CONFIG_CMDLINE_FORCE=y and lacks QCOM_WDT
        with self.assertRaisesRegex(ValueError, "CONFIG_WATCHDOG|panic=0"):
            layout["kconfig_check"](base_cfg)

        out_cfg = self.tmp / "yoga83qr-bootguard.cfg"
        res = layout["kconfig_apply"](base_cfg, out_cfg)
        self.assertTrue(res["ok"])
        self.assertEqual(res["panic_timeout"], 15)
        self.assertFalse(res["nowayout"])
        self.assertIn("panic=15", res["cmdline"].split())
        self.assertNotIn("panic=0", res["cmdline"].split())

        # Legacy root dtb=/YOGA.DTB initrd=/INITRD.GZ flagged when disallowing legacy paths
        with self.assertRaisesRegex(ValueError, "legacy root paths"):
            layout["kconfig_check"](out_cfg, allow_forced_legacy_paths=False)

        slot_cfg = self.tmp / "yoga83qr-slot-bootguard.cfg"
        res2 = layout["kconfig_apply"](base_cfg, slot_cfg, clear_legacy_boot_args=True)
        self.assertTrue(res2["ok"])
        self.assertNotIn("dtb=/YOGA.DTB", res2["cmdline"].split())
        self.assertNotIn("initrd=/INITRD.GZ", res2["cmdline"].split())
        self.assertTrue(layout["kconfig_check"](slot_cfg, allow_forced_legacy_paths=False)["ok"])

    @unittest.skipUnless(shutil.which("dtc") is not None, "dtc unavailable")
    def test_dtc_compiled_mahua_dtb_validation(self):
        dts_lines = [
            '/dts-v1/;',
            '/ {',
            '    compatible = "lenovo,yoga-slim7x-gen11", "qcom,mahua";',
            '    cpus {',
        ]
        phandle = 1
        cpu_phandles = {}
        for c in range(2):
            for i in range(6):
                mpidr = (c << 16) | (i << 8)
                cpu_phandles[(c, i)] = phandle
                dts_lines.extend([
                    f'        cpu_{c}_{i}: cpu@{mpidr:x} {{',
                    f'            reg = <0x0 0x{mpidr:x}>;',
                    f'            phandle = <{phandle}>;',
                    '        };',
                ])
                phandle += 1
        dts_lines.append('        cpu-map {')
        for c in range(2):
            dts_lines.append(f'            cluster{c} {{')
            for i in range(6):
                dts_lines.append(f'                core{i} {{ cpu = <&cpu_{c}_{i}>; }};')
            dts_lines.append('            };')
        dts_lines.extend([
            '        };',
            '    };',
            '    soc@0 {',
            '        pinctrl@f100000 {',
            '            gpio-reserved-ranges = <4 4>, <10 2>, <44 4>, <65 1>;',
            '        };',
            '        thermal-zones {',
            '            tsens0 { trips { crit { type = "critical"; temperature = <115000>; }; }; };',
            '        };',
            '    };',
            '};',
        ])
        dts_file = self.tmp / "mahua-smoke.dts"
        dtb_file = self.tmp / "mahua-smoke.dtb"
        dts_file.write_text("\n".join(dts_lines) + "\n")
        subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", str(dtb_file), str(dts_file)], check=True)
        layout["validate_dtb"](dtb_file.read_bytes(), strict_mahua=True, name=dtb_file.name)


@unittest.skipUnless(os.name == "posix", "Requires POSIX sh for host/boot-guard tests")
class BootGuardIntegrationTests(unittest.TestCase):
    """Test host/boot-guard/sgl-slot-ctl and sgl-boot-confirm in temp sandboxes."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.inputs = self.tmp / "inputs"
        self.inputs.mkdir()

        self.loader = self.inputs / "BOOTAA64.EFI"
        self.loader.write_bytes(make_pe32plus_efi(linux_stub=False, tag=b"ABLOADER"))
        self.a_kernel = self.inputs / "A_SGL.EFI"
        self.a_dtb = self.inputs / "A_YOGA.DTB"
        self.a_initrd = self.inputs / "A_INITRD.GZ"
        self.a_kernel.write_bytes(make_pe32plus_efi(linux_stub=True, tag=b"KERNEL_A"))
        self.a_dtb.write_bytes(make_mahua_dtb(tag=b"DTB_A"))
        self.a_initrd.write_bytes(make_initrd(b"initrd-a"))

        self.b_kernel = self.inputs / "B_SGL.EFI"
        self.b_dtb = self.inputs / "B_YOGA.DTB"
        self.b_initrd = self.inputs / "B_INITRD.GZ"
        self.b_kernel.write_bytes(make_pe32plus_efi(linux_stub=True, tag=b"KERNEL_B"))
        self.b_dtb.write_bytes(make_mahua_dtb(tag=b"DTB_B"))
        self.b_initrd.write_bytes(make_initrd(b"initrd-b"))

        self.esp = self.tmp / "esp"
        (self.esp / "SGL/RECOV").mkdir(parents=True)
        for name, blob in (
            ("SGL.EFI", self.a_kernel.read_bytes()),
            ("YOGA.DTB", self.a_dtb.read_bytes()),
            ("INITRD.GZ", self.a_initrd.read_bytes()),
        ):
            (self.esp / "SGL/RECOV" / name).write_bytes(blob)

        self.mounts = self.tmp / "proc_mounts"
        self.mounts.write_text("/dev/nvme0n1p2 / ext4 rw,relatime 0 0\n")
        self.wdt = self.tmp / "mock_wdt"
        self.wdt.write_bytes(b"")
        self.wdt_id = self.tmp / "wdt_identity"
        self.wdt_id.write_text("qcom-wdt\n")
        self.backup_dir = self.tmp / "backups"

        init_res = self._run_guard("sgl-slot-ctl", "init-state", "--esp", str(self.esp), "--apply")
        self.assertEqual(init_res.returncode, 0, init_res.stderr)
        stage_a = self._run_guard(
            "sgl-slot-ctl", "stage", "A",
            "--kernel", str(self.a_kernel),
            "--dtb", str(self.a_dtb),
            "--initrd", str(self.a_initrd),
            "--backup-dir", str(self.tmp / "init_a_backup"),
            "--esp", str(self.esp),
            "--apply",
        )
        self.assertEqual(stage_a.returncode, 0, stage_a.stderr)
        # Simulate UEFI pre-boot of Slot A and confirm it via sgl-boot-confirm so ABSTATE.BIN and BOOT.CFG stay in sync
        ab_raw = bytearray((self.esp / "SGL/ABSTATE.BIN").read_bytes())
        ab_raw[13] = 0      # last_boot_slot = A
        ab_raw[16 + 1] = 2  # slot[A].tries_remaining = 2
        struct.pack_into("<I", ab_raw, 508, crc32(ab_raw[:508]) & 0xFFFFFFFF)
        (self.esp / "SGL/ABSTATE.BIN").write_bytes(bytes(ab_raw))
        confirm_a = self._run_guard("sgl-boot-confirm", "--esp", str(self.esp), "--wdt-mode", "none")
        self.assertEqual(confirm_a.returncode, 0, confirm_a.stderr)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _env(self, **overrides: str) -> dict[str, str]:
        env = dict(os.environ)
        env.update(
            {
                "SGL_ESP_MOUNT": str(self.esp),
                "SGL_BACKUP_DIR": str(self.backup_dir),
                "SGL_WDT_DEV": str(self.wdt),
                "SGL_SYS_WDT_ID": str(self.wdt_id),
                "SGL_PROC_MOUNTS": str(self.mounts),
                "SGL_SYSTEMD_STATE": "running",
                "SGL_SYSTEMD_FAILED": "",
                "SGL_SYS_FDT": str(self.tmp / "missing_fdt"),
            }
        )
        env.update(overrides)
        return env

    def _run_guard(self, tool: str, *args: str, **env_overrides: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/bin/sh", str(BOOT_GUARD / tool), *args],
            env=self._env(**env_overrides),
            text=True,
            capture_output=True,
            timeout=15,
        )

    def test_slot_ctl_dry_run_apply_wdt_ceiling_and_boot_confirm(self):
        # Verify initial staged ESP via sgl-slot-ctl
        v0 = self._run_guard("sgl-slot-ctl", "verify", "--esp", str(self.esp))
        self.assertEqual(v0.returncode, 0, v0.stderr)

        # WDT ceiling > 32s is rejected
        bad_wdt = self._run_guard("sgl-slot-ctl", "wdt-set", "33", "--esp", str(self.esp))
        self.assertNotEqual(bad_wdt.returncode, 0)

        # Dry-run stage B does not modify ABSTATE.BIN
        before_ab = (self.esp / "SGL/ABSTATE.BIN").read_bytes()
        dry = self._run_guard(
            "sgl-slot-ctl", "stage", "B",
            "--kernel", str(self.b_kernel),
            "--dtb", str(self.b_dtb),
            "--initrd", str(self.b_initrd),
            "--tries", "3",
            "--esp", str(self.esp),
        )
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn("DRY-RUN", dry.stdout)
        self.assertEqual((self.esp / "SGL/ABSTATE.BIN").read_bytes(), before_ab)

        # --apply writes verified backup + stages Slot B
        bdir = self.tmp / "stage_backup"
        applied = self._run_guard(
            "sgl-slot-ctl", "stage", "B",
            "--kernel", str(self.b_kernel),
            "--dtb", str(self.b_dtb),
            "--initrd", str(self.b_initrd),
            "--tries", "3",
            "--backup-dir", str(bdir),
            "--esp", str(self.esp),
            "--apply",
        )
        self.assertEqual(applied.returncode, 0, applied.stderr)
        self.assertTrue((bdir / "SGL/ABSTATE.BIN").is_file())
        self.assertTrue((self.esp / "SGL/ABSTATE.BAK").is_file())

        ab_staged = parse_abstate_bin((self.esp / "SGL/ABSTATE.BIN").read_bytes())
        self.assertEqual(ab_staged["oneshot_slot"], 0xFF)
        self.assertEqual(ab_staged["slots"][0]["priority"], 10)
        self.assertEqual(ab_staged["slots"][1]["priority"], 15)
        self.assertEqual(ab_staged["slots"][1]["tries_remaining"], 3)

        # Simulate UEFI pre-boot setting last_boot_slot=B and decrementing tries 3 -> 2
        ab_raw = bytearray((self.esp / "SGL/ABSTATE.BIN").read_bytes())
        ab_raw[13] = 1   # last_boot_slot = B
        ab_raw[16 + 16 + 1] = 2  # slot[B].tries_remaining = 2
        struct.pack_into("<I", ab_raw, 508, crc32(ab_raw[:508]) & 0xFFFFFFFF)
        (self.esp / "SGL/ABSTATE.BIN").write_bytes(bytes(ab_raw))

        # Degraded systemd and read-only root must abort confirmation
        degraded = self._run_guard("sgl-boot-confirm", "--esp", str(self.esp), SGL_SYSTEMD_STATE="degraded")
        self.assertNotEqual(degraded.returncode, 0)
        self.mounts.write_text("/dev/nvme0n1p2 / ext4 ro,relatime 0 0\n")
        ro_fail = self._run_guard("sgl-boot-confirm", "--esp", str(self.esp))
        self.assertNotEqual(ro_fail.returncode, 0)
        self.mounts.write_text("/dev/nvme0n1p2 / ext4 rw,relatime 0 0\n")

        # Healthy boot confirms Slot B and magic-closes mock QCOM_WDT with 'V'
        ok = self._run_guard("sgl-boot-confirm", "--esp", str(self.esp))
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(self.wdt.read_bytes(), b"1V")

        ab_after = parse_abstate_bin((self.esp / "SGL/ABSTATE.BIN").read_bytes())
        self.assertEqual(ab_after["active_slot"], 1)
        self.assertEqual(ab_after["slots"][1]["successful"], 1)
        self.assertEqual(ab_after["slots"][1]["tries_remaining"], 0)
        self.assertEqual(ab_after["stored_crc"], ab_after["calc_crc"])

        v1 = self._run_guard("sgl-slot-ctl", "verify", "--esp", str(self.esp))
        self.assertEqual(v1.returncode, 0, v1.stderr)

    def test_slot_ctl_rollback_preserves_healthy_slots_and_recovery(self):
        # Stage Slot B and confirm it so both Slot A and Slot B are healthy (ok=1)
        st_b = self._run_guard(
            "sgl-slot-ctl", "stage", "B",
            "--kernel", str(self.b_kernel),
            "--dtb", str(self.b_dtb),
            "--initrd", str(self.b_initrd),
            "--tries", "3",
            "--esp", str(self.esp),
            "--apply",
        )
        self.assertEqual(st_b.returncode, 0, st_b.stderr)

        ab_raw = bytearray((self.esp / "SGL/ABSTATE.BIN").read_bytes())
        ab_raw[13] = 1
        ab_raw[16 + 16 + 1] = 2
        struct.pack_into("<I", ab_raw, 508, crc32(ab_raw[:508]) & 0xFFFFFFFF)
        (self.esp / "SGL/ABSTATE.BIN").write_bytes(bytes(ab_raw))
        conf_b = self._run_guard("sgl-boot-confirm", "--esp", str(self.esp))
        self.assertEqual(conf_b.returncode, 0, conf_b.stderr)

        # Rollback from healthy B -> healthy A must preserve Slot B successful=1
        rb_a = self._run_guard("sgl-slot-ctl", "rollback", "--esp", str(self.esp), "--apply")
        self.assertEqual(rb_a.returncode, 0, rb_a.stderr)
        ab_a = parse_abstate_bin((self.esp / "SGL/ABSTATE.BIN").read_bytes())
        self.assertEqual(ab_a["active_slot"], 0)
        self.assertEqual(ab_a["slots"][0]["priority"], 15)
        self.assertEqual(ab_a["slots"][0]["successful"], 1)
        self.assertEqual(ab_a["slots"][1]["successful"], 1)
        self.assertEqual(ab_a["slots"][1]["priority"], 10)

        # Rollback from healthy A -> healthy B must preserve Slot A successful=1
        rb_b = self._run_guard("sgl-slot-ctl", "rollback", "--esp", str(self.esp), "--apply")
        self.assertEqual(rb_b.returncode, 0, rb_b.stderr)
        ab_b = parse_abstate_bin((self.esp / "SGL/ABSTATE.BIN").read_bytes())
        self.assertEqual(ab_b["active_slot"], 1)
        self.assertEqual(ab_b["slots"][1]["priority"], 15)
        self.assertEqual(ab_b["slots"][0]["successful"], 1)
        self.assertEqual(ab_b["slots"][0]["priority"], 10)

        # Switch back to A, then stage unconfirmed B and cancel it via rollback
        self._run_guard("sgl-slot-ctl", "set-active", "A", "--esp", str(self.esp), "--apply")
        self._run_guard(
            "sgl-slot-ctl", "stage", "B",
            "--kernel", str(self.b_kernel),
            "--dtb", str(self.b_dtb),
            "--initrd", str(self.b_initrd),
            "--tries", "2",
            "--esp", str(self.esp),
            "--apply",
        )
        rb_cancel = self._run_guard("sgl-slot-ctl", "rollback", "--esp", str(self.esp), "--apply")
        self.assertEqual(rb_cancel.returncode, 0, rb_cancel.stderr)
        ab_c = parse_abstate_bin((self.esp / "SGL/ABSTATE.BIN").read_bytes())
        self.assertEqual(ab_c["active_slot"], 0)
        self.assertEqual(ab_c["slots"][0]["priority"], 15)
        self.assertEqual(ab_c["slots"][0]["successful"], 1)
        self.assertEqual(ab_c["slots"][1]["priority"], 0)
        self.assertEqual(ab_c["slots"][1]["successful"], 0)

        # Rollback --to-recovery preserves healthy Slot A
        rb_recov = self._run_guard("sgl-slot-ctl", "rollback", "--to-recovery", "--esp", str(self.esp), "--apply")
        self.assertEqual(rb_recov.returncode, 0, rb_recov.stderr)
        ab_r = parse_abstate_bin((self.esp / "SGL/ABSTATE.BIN").read_bytes())
        self.assertEqual(ab_r["boot_mode"], 1)
        self.assertEqual(ab_r["slots"][0]["successful"], 1)
        self.assertEqual(self._run_guard("sgl-slot-ctl", "verify", "--esp", str(self.esp)).returncode, 0)

    def test_boot_confirm_systemd_states_hash_tamper_and_status_json(self):
        # Stage Slot B and simulate boot
        self._run_guard(
            "sgl-slot-ctl", "stage", "B",
            "--kernel", str(self.b_kernel),
            "--dtb", str(self.b_dtb),
            "--initrd", str(self.b_initrd),
            "--tries", "2",
            "--esp", str(self.esp),
            "--apply",
        )
        ab_raw = bytearray((self.esp / "SGL/ABSTATE.BIN").read_bytes())
        ab_raw[13] = 1
        ab_raw[16 + 16 + 1] = 1
        struct.pack_into("<I", ab_raw, 508, crc32(ab_raw[:508]) & 0xFFFFFFFF)
        (self.esp / "SGL/ABSTATE.BIN").write_bytes(bytes(ab_raw))

        # starting + failed unit must abort
        fail_starting = self._run_guard(
            "sgl-boot-confirm", "--esp", str(self.esp),
            SGL_SYSTEMD_STATE="starting",
            SGL_SYSTEMD_FAILED="broken.service",
        )
        self.assertNotEqual(fail_starting.returncode, 0)

        # Tampered SGL.EFI (valid MZ magic, wrong SHA-256) must abort
        orig_b = (self.esp / "SGL/B/SGL.EFI").read_bytes()
        (self.esp / "SGL/B/SGL.EFI").write_bytes(make_pe32plus_efi(linux_stub=True, tag=b"EVIL_B"))
        tamper_fail = self._run_guard("sgl-boot-confirm", "--esp", str(self.esp))
        self.assertNotEqual(tamper_fail.returncode, 0)
        (self.esp / "SGL/B/SGL.EFI").write_bytes(orig_b)

        # starting with 0 failed units and systemd RuntimeWatchdogUSec=15s confirms & pings (no 'V')
        ok_starting = self._run_guard(
            "sgl-boot-confirm", "--esp", str(self.esp),
            SGL_SYSTEMD_STATE="starting",
            SGL_SYSTEMD_FAILED="",
            SGL_RUNTIME_WDT_USEC="15s",
        )
        self.assertEqual(ok_starting.returncode, 0, ok_starting.stderr)
        self.assertEqual(self.wdt.read_bytes(), b"11")

        st_json = self._run_guard("sgl-slot-ctl", "status", "--json", "--esp", str(self.esp))
        self.assertEqual(st_json.returncode, 0, st_json.stderr)
        parsed = json.loads(st_json.stdout)
        self.assertEqual(parsed["active_slot"], "B")
        self.assertEqual(parsed["slots"]["B"]["ok"], 1)

        wdt_chk = self._run_guard("sgl-slot-ctl", "wdt-check", "--esp", str(self.esp))
        self.assertEqual(wdt_chk.returncode, 0, wdt_chk.stderr)
        self.assertIn("max=32s", wdt_chk.stdout)

    def test_c_header_static_layout_and_constants_parity(self):
        hdr = AB_HEADER.read_text()
        self.assertIn("#define SGL_AB_MAGIC            0x414C4753U", hdr)
        self.assertIn("#define SGL_AB_STATE_VERSION    1U", hdr)
        self.assertIn("#define SGL_AB_SECTOR_SIZE      512U", hdr)
        self.assertIn("#define SGL_AB_CRC_LEN          508U", hdr)
        self.assertIn("#define SGL_QCOM_WDT_MAX_SEC    32U", hdr)
        self.assertIn("#define SGL_AB_MAX_PRIORITY     15U", hdr)
        self.assertIn("#define SGL_AB_MAX_TRIES        7U", hdr)
        self.assertIn("sgl_u8  reserved[432];", hdr)
        self.assertIn("_Static_assert(sizeof(sgl_ab_slot_info_t) == 16", hdr)
        self.assertIn("_Static_assert(sizeof(sgl_ab_state_t) == SGL_AB_SECTOR_SIZE", hdr)
        self.assertIn("_Static_assert(offsetof(sgl_ab_state_t, crc32) == SGL_AB_CRC_LEN", hdr)

        # Verify struct packing sums match 16 B and 512 B
        self.assertEqual(struct.calcsize("<BBBBI8s"), 16)
        self.assertEqual(struct.calcsize("<IHHIBBBB") + 3 * 16 + struct.calcsize("<HHII") + 432 + 4, 512)

        for script_name in ("sgl-boot-confirm", "sgl-slot-ctl"):
            sh_txt = (BOOT_GUARD / script_name).read_text()
            self.assertIn("WDT_MAX_SEC=32", sh_txt)
            self.assertIn("AB_MAGIC=1095518035", sh_txt)
            self.assertIn("AB_SECTOR_SIZE=512", sh_txt)
            self.assertIn("AB_CRC_LEN=508", sh_txt)

    @unittest.skipUnless(
        any(shutil.which(c) is not None for c in ("cc", "gcc", "clang")),
        "C compiler unavailable",
    )
    def test_c_header_binary_layout_parity(self):
        cc = next(c for c in ("cc", "gcc", "clang") if shutil.which(c) is not None)
        c_src = self.tmp / "check_ab.c"
        c_bin = self.tmp / "check_ab"
        c_src.write_text(
            f'#define SGL_AB_HOST 1\n'
            f'#include "{AB_HEADER}"\n'
            '#include <stdio.h>\n'
            'int main(void) {\n'
            '  sgl_ab_state_t st;\n'
            '  sgl_ab_init_default(&st);\n'
            '  if (!sgl_ab_validate(&st)) return 2;\n'
            '  if (sgl_ab_stage_slot(&st, SGL_SLOT_B, 15, 2) != 0) return 3;\n'
            '  if (sgl_ab_select_slot(&st) != SGL_SLOT_B) return 4;\n'
            '  if (sgl_ab_begin_boot(&st, SGL_SLOT_B) != 0) return 5;\n'
            '  if (sgl_ab_confirm_boot(&st) != 0) return 6;\n'
            '  printf("%zu:%u\\n", sizeof(st), st.active_slot);\n'
            '  return 0;\n'
            '}\n'
        )
        subprocess.run([cc, "-std=c11", "-Wall", "-Werror", str(c_src), "-o", str(c_bin)], check=True)
        out = subprocess.run([str(c_bin)], check=True, text=True, capture_output=True).stdout.strip()
        self.assertEqual(out, "512:1")


if __name__ == "__main__":
    unittest.main()
