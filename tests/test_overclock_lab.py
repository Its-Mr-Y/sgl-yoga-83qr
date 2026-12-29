"""Tests for the opt-in 83QR Mahua performance & overclock lab.

Covers:
  - scripts/oc-safety-check.py positive and negative safety invariants
    (rejecting >115C / >120C critical trips, over-voltage regulator edits,
    weakened GPIO 65 EC reset reservation, stripped GPU ACD levels, and
    cluster-2 phantom nodes/labels);
  - cpp-13 + dtc compilation and fdtoverlay application of all 3 overlays
    onto the Mahua base DTB (plus audit-v12 verification);
  - host/tuning/sgl-cpu-turbo and host/tuning/sgl-gpu-oc-ctl bash syntax,
    help/usage, mock-sysfs operations, and >95C thermal auto-stepdown/abort;
  - opt-in isolation invariants (unmodified reference DTS SHA-256, kernel
    config fragment syntax, not wired into default builds).
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
OVERLAYS_DIR = REPO / "hardware" / "overlays"
TUNING_DIR = REPO / "host" / "tuning"
KERNEL_FRAG = REPO / "kernel" / "perf-overclock-lab.txt"
BOARD_DTS = REPO / "hardware" / "glymur-lenovo-yoga-slim7x.dts"
EXPECTED_BOARD_SHA = "daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c"

OVERLAY_FILES = (
    OVERLAYS_DIR / "yoga-83qr-thermal-headroom.dtso",
    OVERLAYS_DIR / "yoga-83qr-gpu-oc-exp.dtso",
    OVERLAYS_DIR / "yoga-83qr-nvme-perf.dtso",
)


def _load_oc_safety_check():
    path = SCRIPTS / "oc-safety-check.py"
    spec = importlib.util.spec_from_file_location("oc_safety_check", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


OC = _load_oc_safety_check()


def _tool_env() -> dict[str, str]:
    return OC._tool_env()


def _find_upstream_ref() -> Path | None:
    candidates = []
    if env_ref := os.environ.get("SGL_UPSTREAM_REF"):
        candidates.append(Path(env_ref))
    candidates.append(REPO.parent.parent / "upstream-ref")
    candidates.append(Path.home() / "sgl-swarm" / "upstream-ref")
    for cand in candidates:
        if (cand / "v7.4" / "arch/arm64/boot/dts/qcom").is_dir():
            return cand
    return None


def _has_dt_toolchain(env: dict[str, str]) -> bool:
    cpp = shutil.which("cpp-13", path=env.get("PATH")) or shutil.which("cpp", path=env.get("PATH"))
    dtc = shutil.which("dtc", path=env.get("PATH"))
    fdtoverlay = shutil.which("fdtoverlay", path=env.get("PATH"))
    return bool(cpp and dtc and fdtoverlay and _find_upstream_ref() is not None)


def _build_synthetic_fdt(tree: dict[str, dict[str, bytes]]) -> bytes:
    """Build a valid minimal big-endian FDT (.dtb or .dtbo) from {path: {prop: bytes}}."""
    # Convert flat path dictionary into a nested node tree.
    root: dict = {"_props": {}, "_children": {}}
    for path, props in tree.items():
        if path == "/":
            root["_props"] = dict(props)
            continue
        cur = root
        for part in path.strip("/").split("/"):
            cur = cur["_children"].setdefault(part, {"_props": {}, "_children": {}})
        cur["_props"] = dict(props)

    strings_buf = bytearray()
    string_offsets: dict[str, int] = {}

    def str_offset(name: str) -> int:
        if name not in string_offsets:
            string_offsets[name] = len(strings_buf)
            strings_buf.extend(name.encode("ascii") + b"\0")
        return string_offsets[name]

    struct_buf = bytearray()

    def pad4(buf: bytearray) -> None:
        while len(buf) % 4:
            buf.append(0)

    def emit_node(name: str, node: dict) -> None:
        struct_buf.extend(struct.pack(">I", 1))  # FDT_BEGIN_NODE
        struct_buf.extend(name.encode("ascii") + b"\0")
        pad4(struct_buf)
        for k, v in node["_props"].items():
            struct_buf.extend(struct.pack(">III", 3, len(v), str_offset(k)))
            struct_buf.extend(v)
            pad4(struct_buf)
        for child_name, child_node in node["_children"].items():
            emit_node(child_name, child_node)
        struct_buf.extend(struct.pack(">I", 2))  # FDT_END_NODE

    emit_node("", root)
    struct_buf.extend(struct.pack(">I", 9))  # FDT_END

    header_size = 40
    mem_rsvmap = b"\0" * 16  # single empty terminator entry
    off_mem_rsvmap = header_size
    off_dt_struct = off_mem_rsvmap + len(mem_rsvmap)
    off_dt_strings = off_dt_struct + len(struct_buf)
    totalsize = off_dt_strings + len(strings_buf)

    header = struct.pack(
        ">10I",
        0xD00DFEED,
        totalsize,
        off_dt_struct,
        off_dt_strings,
        off_mem_rsvmap,
        17,  # version
        16,  # last_comp_version
        0,   # boot_cpuid_phys
        len(strings_buf),
        len(struct_buf),
    )
    return header + mem_rsvmap + bytes(struct_buf) + bytes(strings_buf)


def _u32(val: int) -> bytes:
    return struct.pack(">I", val)


def _u64(val: int) -> bytes:
    return struct.pack(">Q", val)


def _u32s(*vals: int) -> bytes:
    return struct.pack(f">{len(vals)}I", *vals)


def _make_valid_mahua_tree() -> dict[str, dict[str, bytes]]:
    """Construct a minimal synthetic Mahua DTB passing all 5 oc-safety-check invariants."""
    tree: dict[str, dict[str, bytes]] = {
        "/": {"compatible": b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0"},
        "/cpus": {},
        "/cpus/cpu-map": {},
        "/cpus/cpu-map/cluster0": {},
        "/cpus/cpu-map/cluster1": {},
        "/soc@0": {},
        "/soc@0/arbiter@c400000": {},
        "/soc@0/arbiter@c400000/spmi@c426000": {},
        "/soc@0/arbiter@c400000/spmi@c426000/pmic@2": {},
        "/soc@0/pinctrl@f100000": {
            "compatible": b"qcom,glymur-tlmm\0",
            "phandle": _u32(100),
            "gpio-controller": b"",
            "#gpio-cells": _u32(2),
            "gpio-reserved-ranges": _u32s(4, 4, 10, 2, 44, 4, 65, 1),
        },
        "/soc@0/gpu@3d00000": {
            "compatible": b"qcom,adreno-44060000\0qcom,adreno\0",
            "operating-points-v2": _u32(200),
        },
        "/soc@0/gpu@3d00000/opp-table": {
            "compatible": b"operating-points-v2-adreno\0operating-points-v2\0",
            "phandle": _u32(200),
        },
        "/soc@0/gpu@3d00000/opp-table/opp-310000000": {"opp-hz": _u64(310_000_000)},
        "/soc@0/gpu@3d00000/opp-table/opp-572000000": {
            "opp-hz": _u64(572_000_000),
            "qcom,opp-acd-level": _u32(0xE02D5FFD),
        },
        "/soc@0/gpu@3d00000/opp-table/opp-1550000000": {
            "opp-hz": _u64(1_550_000_000),
            "qcom,opp-acd-level": _u32(0xA8295FFD),
        },
        "/soc@0/gmu@3d6c000": {
            "compatible": b"qcom,adreno-gmu-x285.0\0qcom,adreno-gmu\0",
            "qcom,qmp": _u32(300),
        },
        "/regulator-nvme": {
            "regulator-name": b"VREG_NVME_3P3\0",
            "regulator-min-microvolt": _u32(3_300_000),
            "regulator-max-microvolt": _u32(3_300_000),
        },
        "/thermal-zones": {},
        "/thermal-zones/cpu-0-0-0-thermal": {},
        "/thermal-zones/cpu-0-0-0-thermal/trips": {},
        "/thermal-zones/cpu-0-0-0-thermal/trips/trip-point-crit": {
            "temperature": _u32(115_000),
            "hysteresis": _u32(2_000),
            "type": b"critical\0",
        },
        "/thermal-zones/gpu-0-0-thermal": {},
        "/thermal-zones/gpu-0-0-thermal/trips": {},
        "/thermal-zones/gpu-0-0-thermal/trips/trip-point-crit": {
            "temperature": _u32(115_000),
            "hysteresis": _u32(2_000),
            "type": b"critical\0",
        },
    }
    ph = 10
    for cluster in range(2):
        for core in range(6):
            mpidr = (cluster << 16) | (core << 8)
            tree[f"/cpus/cpu@{mpidr:x}"] = {"reg": _u64(mpidr), "phandle": _u32(ph)}
            tree[f"/cpus/cpu-map/cluster{cluster}/core{core}"] = {"cpu": _u32(ph)}
            ph += 1
    return tree


def _make_overlay_tree(target_label: str, overlay_nodes: dict[str, dict[str, bytes]]) -> dict[str, dict[str, bytes]]:
    tree: dict[str, dict[str, bytes]] = {
        "/": {},
        "/fragment@0": {"target": _u32(0xFFFFFFFF)},
        "/fragment@0/__overlay__": {},
        "/__fixups__": {target_label: f"/fragment@0:target:0\0".encode("ascii")},
    }
    for rel_path, props in overlay_nodes.items():
        full = "/fragment@0/__overlay__" + ("" if not rel_path else f"/{rel_path.strip('/')}")
        tree[full] = props
    return tree


class OptInIsolationTests(unittest.TestCase):
    def test_reference_board_dts_unmodified(self):
        sha = hashlib.sha256(BOARD_DTS.read_bytes()).hexdigest()
        self.assertEqual(sha, EXPECTED_BOARD_SHA)

    def test_not_wired_into_default_builds(self):
        for script_name in ("mahua.py", "hw-kernel.py", "full-kernel.py"):
            content = (SCRIPTS / script_name).read_text(encoding="utf-8")
            self.assertNotIn("perf-overclock-lab", content)
            self.assertNotIn("yoga-83qr-gpu-oc-exp", content)
            self.assertNotIn("yoga-83qr-thermal-headroom", content)
            self.assertNotIn("yoga-83qr-nvme-perf", content)

    def test_kernel_fragment_has_expected_kconfig_symbols(self):
        lines = [
            ln.strip()
            for ln in KERNEL_FRAG.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        expected = {
            "CPU_FREQ",
            "ARM_SCMI_PROTOCOL",
            "ARM_SCMI_CPUFREQ",
            "CPU_FREQ_GOV_PERFORMANCE",
            "CPU_FREQ_GOV_SCHEDUTIL",
            "CPU_FREQ_GOV_USERSPACE",
            "QCOM_TSENS",
            "THERMAL_GOV_STEP_WISE",
            "THERMAL_GOV_POWER_ALLOCATOR",
            "THERMAL_WRITABLE_TRIPS",
            "PM_DEVFREQ",
            "DEVFREQ_GOV_PERFORMANCE",
            "QCOM_ICC_BWMON",
            "MQ_IOSCHED_KYBER",
        }
        self.assertTrue(expected.issubset(set(lines)))
        for sym in lines:
            self.assertRegex(sym, r"^[A-Z0-9_]+$")

    def test_yocto_perf_lab_fragment_and_kas_opt_in(self):
        cfg_path = REPO / "meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-perf-lab.cfg"
        bbappend_path = REPO / "meta-sgl-lenovo-glymur/recipes-kernel/linux/linux-yocto_%.bbappend"
        kas_path = REPO / "kas/yoga-83qr-perf-lab.yml"
        cfg_text = cfg_path.read_text(encoding="utf-8")
        for req in (
            "CONFIG_DRM=y",
            "CONFIG_DRM_MSM=y",
            "CONFIG_COMMON_CLK_QCOM=y",
            "CONFIG_CLK_GLYMUR_GCC=y",
            "CONFIG_QCOM_RPMH=y",
            "CONFIG_QCOM_RPMHPD=y",
            "CONFIG_QCOM_GDSC=y",
            "CONFIG_QCOM_COMMAND_DB=y",
            "CONFIG_QCOM_SMEM=y",
            "CONFIG_NVME_CORE=y",
            "CONFIG_BLK_DEV_NVME=y",
            "CONFIG_IOMMU_SUPPORT=y",
            "CONFIG_ARM_SMMU=y",
            "CONFIG_ARM_SMMU_V3=y",
        ):
            self.assertIn(req, cfg_text)
        self.assertNotIn("=m", cfg_text)

        bbappend_text = bbappend_path.read_text(encoding="utf-8")
        self.assertIn("SGL_PERF_LAB", bbappend_text)
        self.assertIn("yoga-83qr-perf-lab.cfg", bbappend_text)

        kas_text = kas_path.read_text(encoding="utf-8")
        self.assertNotIn("LAYERDIR_sglyoga", kas_text)
        self.assertIn('SGL_PERF_LAB = "1"', kas_text)


class OverlayDtcAndFdtOverlayTests(unittest.TestCase):
    def test_all_three_overlays_compile_and_stack_with_fdtoverlay(self):
        env = _tool_env()
        upstream_ref = _find_upstream_ref()
        if not _has_dt_toolchain(env) or upstream_ref is None:
            self.skipTest("cpp-13/dtc/fdtoverlay or upstream-ref not available")

        audit_v12 = runpy.run_path(str(SCRIPTS / "audit-v12.py"))
        with tempfile.TemporaryDirectory(prefix="test_oc_dt_") as td:
            tdir = Path(td)
            base_dtb = OC._build_base_mahua_dtb(tdir, upstream_ref, "v7.4", REPO, env)
            self.assertIsNotNone(base_dtb, "failed to build base Mahua DTB")

            dtbos: list[Path] = []
            for dtso in OVERLAY_FILES:
                self.assertTrue(dtso.is_file(), f"missing overlay {dtso}")
                txt = dtso.read_text(encoding="utf-8")
                self.assertIn("/dts-v1/;", txt)
                self.assertIn("/plugin/;", txt)

                dtbo = tdir / f"{dtso.stem}.dtbo"
                ok, msg = OC._compile_dts(dtso, dtbo, upstream_ref, "v7.4", REPO, env, is_overlay=True)
                self.assertTrue(ok, f"{dtso.name} failed compile: {msg}")
                self.assertEqual(dtbo.read_bytes()[:4], b"\xd0\x0d\xfe\xed")
                dtbos.append(dtbo)

                single_merged = tdir / f"merged-{dtso.stem}.dtb"
                res = subprocess.run(
                    ["fdtoverlay", "-i", str(base_dtb), "-o", str(single_merged), str(dtbo)],
                    env=env, capture_output=True, text=True,
                )
                self.assertEqual(res.returncode, 0, f"fdtoverlay failed for {dtso.name}: {res.stderr}")
                audit_v12["audit"](audit_v12["nodes"](single_merged.read_bytes()))

            # Stack all 3 overlays together onto the Mahua base DTB.
            stacked_dtb = tdir / "stacked-mahua-oc.dtb"
            res = subprocess.run(
                ["fdtoverlay", "-i", str(base_dtb), "-o", str(stacked_dtb), *(str(p) for p in dtbos)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(res.returncode, 0, f"stacked fdtoverlay failed: {res.stderr}")

            # Verify both audit-v12 and oc-safety-check pass on the stacked DTB.
            props = OC.parse_fdt(stacked_dtb.read_bytes())
            audit_v12["audit"](props)
            report = OC.audit_file(stacked_dtb, base_dtb=base_dtb, ref="v7.4", upstream_ref=upstream_ref)
            self.assertTrue(report["ok"], f"stacked DTB failed oc-safety-check: {report['errors']}")

            # Verify expected properties from all 3 overlays landed cleanly.
            self.assertIn(b"qcom,adreno-44060000\0", props["/soc@0/gpu@3d00000"]["compatible"])
            self.assertIn(b"qcom,adreno-gmu-x285.0\0", props["/soc@0/gmu@3d6c000"]["compatible"])
            self.assertIn("qcom,qmp", props["/soc@0/gmu@3d6c000"])
            for hz, acd in ((1_550_000_000, 0xA8295FFD), (1_700_000_000, 0x88295FFD), (1_850_000_000, 0x88285FFD)):
                opp = props[f"/soc@0/gpu@3d00000/opp-table/opp-{hz}"]
                self.assertEqual(OC.u32_be(opp["opp-supported-hw"]), 0xF)
                self.assertEqual(OC.u32_be(opp["qcom,opp-acd-level"]), acd)

            self.assertEqual(OC.u32_be(props["/soc@0/pcie@1b40000"]["max-link-speed"]), 5)
            self.assertEqual(
                OC.u32_list(props["/soc@0/pcie@1b40000/opp-table/opp-128000000-5"]["opp-peak-kBps"]),
                [15753000, 1000000],
            )
            for cluster in range(2):
                for core in range(6):
                    for sensor in range(2):
                        z = f"/thermal-zones/cpu-{cluster}-{core}-{sensor}-thermal"
                        self.assertEqual(OC.s32_be(props[f"{z}/trips/trip-point-passive"]["temperature"]), 90_000)
                        self.assertEqual(OC.s32_be(props[f"{z}/trips/trip-point-hot"]["temperature"]), 98_000)
                        self.assertEqual(
                            OC.s32_be(props[f"{z}/trips/cpu-{cluster}-{core}-{sensor}-critical"]["temperature"]),
                            115_000,
                        )
            for idx in (2, 3, 4):
                z = f"/thermal-zones/gpuss-{idx}-thermal"
                self.assertEqual(OC.s32_be(props[f"{z}/trips/trip-point-passive"]["temperature"]), 85_000)
                self.assertEqual(OC.s32_be(props[f"{z}/trips/trip-point0"]["temperature"]), 90_000)
                self.assertEqual(
                    OC.s32_be(props[f"{z}/trips/gpuss-{idx}-critical"]["temperature"]),
                    115_000,
                )


class OcSafetyCheckTests(unittest.TestCase):
    def test_real_overlays_pass_oc_safety_check_cli(self):
        env = _tool_env()
        if not _has_dt_toolchain(env):
            self.skipTest("cpp-13/dtc/fdtoverlay or upstream-ref not available")
        rc = OC.main([*(str(p) for p in OVERLAY_FILES), "--ref", "v7.4"])
        self.assertEqual(rc, 0)

    def test_synthetic_valid_mahua_dtb_passes(self):
        with tempfile.TemporaryDirectory() as td:
            dtb = Path(td) / "valid.dtb"
            dtb.write_bytes(_build_synthetic_fdt(_make_valid_mahua_tree()))
            report = OC.audit_file(dtb, no_merge=True)
            self.assertTrue(report["ok"], report["errors"])

    def test_rejects_unsafe_critical_trip_above_115c_and_120c(self):
        for unsafe_mc in (116_000, 125_000, 130_000):
            with self.subTest(unsafe_mc=unsafe_mc):
                # 1) Full DTB mutation
                tree = _make_valid_mahua_tree()
                tree["/thermal-zones/cpu-0-0-0-thermal/trips/trip-point-crit"]["temperature"] = _u32(unsafe_mc)
                with tempfile.TemporaryDirectory() as td:
                    dtb = Path(td) / "hot-crit.dtb"
                    dtb.write_bytes(_build_synthetic_fdt(tree))
                    report = OC.audit_file(dtb, no_merge=True)
                    self.assertFalse(report["ok"])
                    self.assertTrue(any("exceeds 115000 mC" in e for e in report["errors"]), report["errors"])

                    # 2) Overlay .dtbo mutation
                    ov = _make_overlay_tree(
                        "thermal_zones",
                        {
                            "cpu-0-0-0-thermal/trips/trip-point-crit": {
                                "temperature": _u32(unsafe_mc),
                                "type": b"critical\0",
                            }
                        },
                    )
                    dtbo = Path(td) / "hot-crit.dtbo"
                    dtbo.write_bytes(_build_synthetic_fdt(ov))
                    ov_report = OC.audit_file(dtbo, no_merge=True)
                    self.assertFalse(ov_report["ok"])
                    self.assertTrue(any("critical trip" in e for e in ov_report["errors"]), ov_report["errors"])

    def test_rejects_unsafe_overvoltage_regulator_edits(self):
        # 1) Full DTB: bumping VREG_NVME_3P3 above 3,300,000 uV (e.g., 3.6 V)
        tree = _make_valid_mahua_tree()
        tree["/regulator-nvme"]["regulator-max-microvolt"] = _u32(3_600_000)
        with tempfile.TemporaryDirectory() as td:
            dtb = Path(td) / "overvolt.dtb"
            dtb.write_bytes(_build_synthetic_fdt(tree))
            report = OC.audit_file(dtb, no_merge=True)
            self.assertFalse(report["ok"])
            self.assertTrue(any("exceeds original board max" in e for e in report["errors"]), report["errors"])

            # 2) Overlay .dtbo: bumping vreg_l15b_e0 (baseline 1,800,000 uV) to 1,950,000 uV
            ov = _make_overlay_tree(
                "vreg_l15b_e0",
                {"": {"regulator-max-microvolt": _u32(1_950_000)}},
            )
            dtbo = Path(td) / "overvolt.dtbo"
            dtbo.write_bytes(_build_synthetic_fdt(ov))
            ov_report = OC.audit_file(dtbo, no_merge=True)
            self.assertFalse(ov_report["ok"])
            self.assertTrue(any("exceeds board max" in e for e in ov_report["errors"]), ov_report["errors"])

            # 3) Overlay .dtbo: inverted min > max
            ov_inv = _make_overlay_tree(
                "vreg_s8f_e0",
                {
                    "": {
                        "regulator-min-microvolt": _u32(950_000),
                        "regulator-max-microvolt": _u32(900_000),
                    }
                },
            )
            dtbo_inv = Path(td) / "inverted.dtbo"
            dtbo_inv.write_bytes(_build_synthetic_fdt(ov_inv))
            inv_report = OC.audit_file(dtbo_inv, no_merge=True)
            self.assertFalse(inv_report["ok"])
            self.assertTrue(any("inverted voltage" in e for e in inv_report["errors"]), inv_report["errors"])

    def test_rejects_weakened_gpio65_ec_reset_reservation(self):
        tree = _make_valid_mahua_tree()
        tree["/soc@0/pinctrl@f100000"]["gpio-reserved-ranges"] = _u32s(4, 4, 10, 2, 44, 4)
        with tempfile.TemporaryDirectory() as td:
            dtb = Path(td) / "bad-gpio65.dtb"
            dtb.write_bytes(_build_synthetic_fdt(tree))
            report = OC.audit_file(dtb, no_merge=True)
            self.assertFalse(report["ok"])
            self.assertTrue(any("GPIO 65" in e for e in report["errors"]), report["errors"])

    def test_rejects_missing_or_corrupted_gpu_acd_level(self):
        tree = _make_valid_mahua_tree()
        del tree["/soc@0/gpu@3d00000/opp-table/opp-1550000000"]["qcom,opp-acd-level"]
        with tempfile.TemporaryDirectory() as td:
            dtb = Path(td) / "no-acd.dtb"
            dtb.write_bytes(_build_synthetic_fdt(tree))
            report = OC.audit_file(dtb, no_merge=True)
            self.assertFalse(report["ok"])
            self.assertTrue(any("qcom,opp-acd-level" in e for e in report["errors"]), report["errors"])

            # Overlay adding a new GPU OPP >= 572 MHz without ACD must also fail
            ov = _make_overlay_tree(
                "gpu_opp_table",
                {"opp-1900000000": {"opp-hz": _u64(1_900_000_000)}},
            )
            dtbo = Path(td) / "new-opp-no-acd.dtbo"
            dtbo.write_bytes(_build_synthetic_fdt(ov))
            ov_report = OC.audit_file(dtbo, no_merge=True)
            self.assertFalse(ov_report["ok"])
            self.assertTrue(any("qcom,opp-acd-level" in e for e in ov_report["errors"]), ov_report["errors"])

    def test_rejects_cluster2_phantom_labels(self):
        with tempfile.TemporaryDirectory() as td:
            ov = _make_overlay_tree("cpu12", {"": {"status": b"okay\0"}})
            dtbo = Path(td) / "cluster2.dtbo"
            dtbo.write_bytes(_build_synthetic_fdt(ov))
            report = OC.audit_file(dtbo, no_merge=True)
            self.assertFalse(report["ok"])
            self.assertTrue(any("cluster-2" in e for e in report["errors"]), report["errors"])

    def test_rejects_dtso_unsafe_125c_critical_trip(self):
        env = _tool_env()
        upstream_ref = _find_upstream_ref()
        if not _has_dt_toolchain(env) or upstream_ref is None:
            self.skipTest("cpp-13/dtc/fdtoverlay or upstream-ref not available")
        with tempfile.TemporaryDirectory() as td:
            bad_dtso = Path(td) / "bad-125c.dtso"
            bad_dtso.write_text(
                '/dts-v1/;\n/plugin/;\n'
                '&thermal_zones {\n'
                '    cpu-0-0-0-thermal {\n'
                '        trips {\n'
                '            trip-point-crit {\n'
                '                temperature = <125000>;\n'
                '                type = "critical";\n'
                '            };\n'
                '        };\n'
                '    };\n'
                '};\n',
                encoding="utf-8",
            )
            res = OC.audit_file(bad_dtso, ref="v7.4", upstream_ref=upstream_ref)
            self.assertFalse(res["ok"])
            self.assertTrue(any("115000" in e for e in res["errors"]), res["errors"])


class HostTuningToolsTests(unittest.TestCase):
    def _run_tool(self, script: str, args: list[str], env_extra: dict[str, str]) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env.update(env_extra)
        return subprocess.run(
            ["bash", str(TUNING_DIR / script), *args],
            env=env, capture_output=True, text=True, check=False,
        )

    def _setup_mock_sysfs(self, root: Path, temp_mc: int = 62_000) -> tuple[Path, Path]:
        sysfs = root / "sys"
        state = root / "state"
        cpufreq = sysfs / "devices/system/cpu/cpufreq"
        cpufreq.mkdir(parents=True)
        (cpufreq / "boost").write_text("0\n", encoding="utf-8")

        specs = [
            ("policy0", "0-5", "3420000", "2000000 2800000 3420000"),
            ("policy6", "6-11", "4030000", "2400000 3400000 4030000"),
        ]
        for pname, rel, hwmax, freqs in specs:
            p = cpufreq / pname
            (p / "schedutil").mkdir(parents=True)
            (p / "related_cpus").write_text(f"{rel}\n", encoding="utf-8")
            (p / "scaling_available_governors").write_text("schedutil performance powersave\n", encoding="utf-8")
            (p / "scaling_governor").write_text("schedutil\n", encoding="utf-8")
            (p / "cpuinfo_min_freq").write_text("1000000\n", encoding="utf-8")
            (p / "cpuinfo_max_freq").write_text(f"{hwmax}\n", encoding="utf-8")
            (p / "scaling_min_freq").write_text("1000000\n", encoding="utf-8")
            (p / "scaling_cur_freq").write_text("2000000\n", encoding="utf-8")
            (p / "scaling_max_freq").write_text(f"{hwmax}\n", encoding="utf-8")
            (p / "scaling_available_frequencies").write_text(f"{freqs}\n", encoding="utf-8")
            (p / "schedutil/rate_limit_us").write_text("2000\n", encoding="utf-8")

        gpu_df = sysfs / "class/devfreq/3d00000.gpu"
        gpu_df.mkdir(parents=True)
        (gpu_df / "governor").write_text("msm-adreno-tz\n", encoding="utf-8")
        (gpu_df / "available_governors").write_text("msm-adreno-tz performance simple_ondemand\n", encoding="utf-8")
        (gpu_df / "cur_freq").write_text("572000000\n", encoding="utf-8")
        (gpu_df / "min_freq").write_text("310000000\n", encoding="utf-8")
        (gpu_df / "max_freq").write_text("1350000000\n", encoding="utf-8")
        (gpu_df / "available_frequencies").write_text(
            "310000000 572000000 915000000 1350000000 1550000000 1700000000 1850000000\n",
            encoding="utf-8",
        )

        tz = sysfs / "class/thermal/thermal_zone0"
        tz.mkdir(parents=True)
        (tz / "type").write_text("cpu-1-0-0-thermal\n", encoding="utf-8")
        (tz / "temp").write_text(f"{temp_mc}\n", encoding="utf-8")
        tz_gpu = sysfs / "class/thermal/thermal_zone1"
        tz_gpu.mkdir(parents=True)
        (tz_gpu / "type").write_text("gpuss-2-thermal\n", encoding="utf-8")
        (tz_gpu / "temp").write_text(f"{temp_mc}\n", encoding="utf-8")
        return sysfs, state

    def test_bash_syntax_and_help(self):
        for name in ("sgl-cpu-turbo", "sgl-gpu-oc-ctl"):
            p = TUNING_DIR / name
            self.assertTrue(p.is_file(), f"missing {p}")
            syn = subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True)
            self.assertEqual(syn.returncode, 0, f"bash -n failed for {name}: {syn.stderr}")
            hlp = subprocess.run(["bash", str(p), "--help"], capture_output=True, text=True)
            self.assertEqual(hlp.returncode, 0, f"--help failed for {name}: {hlp.stderr}")
            self.assertIn("Usage:", hlp.stdout)

    def test_cpu_turbo_mock_sysfs_and_thermal_stepdown(self):
        with tempfile.TemporaryDirectory() as td:
            sysfs, state = self._setup_mock_sysfs(Path(td), temp_mc=64_000)
            env = {"SGL_SYSFS_ROOT": str(sysfs), "SGL_STATE_DIR": str(state)}

            st = self._run_tool("sgl-cpu-turbo", ["status"], env)
            self.assertEqual(st.returncode, 0, st.stderr)
            self.assertIn("Cluster 0 (Oryon 2-2, cpus: 0-5)", st.stdout)
            self.assertIn("Cluster 1 (Oryon 2-1 prime, cpus: 6-11)", st.stdout)

            en = self._run_tool("sgl-cpu-turbo", ["enable", "--rate-limit-us", "500"], env)
            self.assertEqual(en.returncode, 0, en.stderr)
            self.assertEqual((sysfs / "devices/system/cpu/cpufreq/boost").read_text().strip(), "1")
            self.assertEqual((sysfs / "devices/system/cpu/cpufreq/policy6/schedutil/rate_limit_us").read_text().strip(), "500")

            # Refuses unsafe watchdog threshold > 105000 mC
            bad_thresh = self._run_tool("sgl-cpu-turbo", ["watchdog", "--threshold-mc", "110000", "--once"], env)
            self.assertNotEqual(bad_thresh.returncode, 0)

            # Over-threshold (>95 C) auto-steps down boost=0, rate_limit_us=2000, caps max_freq
            (sysfs / "class/thermal/thermal_zone0/temp").write_text("97500\n", encoding="utf-8")
            wd = self._run_tool("sgl-cpu-turbo", ["watchdog", "--once"], env)
            self.assertEqual(wd.returncode, 1)
            self.assertEqual((sysfs / "devices/system/cpu/cpufreq/boost").read_text().strip(), "0")
            self.assertEqual((sysfs / "devices/system/cpu/cpufreq/policy6/schedutil/rate_limit_us").read_text().strip(), "2000")
            self.assertLess(int((sysfs / "devices/system/cpu/cpufreq/policy6/scaling_max_freq").read_text().strip()), 4_030_000)

            # Refuses enabling boost while thermal zone > 95 C
            refuse = self._run_tool("sgl-cpu-turbo", ["boost", "on"], env)
            self.assertNotEqual(refuse.returncode, 0)

            # Restore stock when cooled
            (sysfs / "class/thermal/thermal_zone0/temp").write_text("55000\n", encoding="utf-8")
            stk = self._run_tool("sgl-cpu-turbo", ["stock"], env)
            self.assertEqual(stk.returncode, 0, stk.stderr)
            self.assertEqual((sysfs / "devices/system/cpu/cpufreq/policy6/scaling_max_freq").read_text().strip(), "4030000")

    def test_gpu_oc_ctl_mock_sysfs_and_thermal_abort(self):
        with tempfile.TemporaryDirectory() as td:
            sysfs, state = self._setup_mock_sysfs(Path(td), temp_mc=61_000)
            env = {"SGL_SYSFS_ROOT": str(sysfs), "SGL_STATE_DIR": str(state)}

            st = self._run_tool("sgl-gpu-oc-ctl", ["status"], env)
            self.assertEqual(st.returncode, 0, st.stderr)
            self.assertIn("UNLOCKED (TURBO_L3/L4/L5 visible)", st.stdout)

            # Rejects unlisted OPP frequency
            bad_opp = self._run_tool("sgl-gpu-oc-ctl", ["set", "--max", "1999M"], env)
            self.assertNotEqual(bad_opp.returncode, 0)

            # Rejects unsafe watchdog threshold > 105000 mC
            bad_thresh = self._run_tool("sgl-gpu-oc-ctl", ["watchdog", "--threshold-mc", "116000", "--once"], env)
            self.assertNotEqual(bad_thresh.returncode, 0)

            # Sets valid TURBO_L4 OPP + performance governor
            set_ok = self._run_tool("sgl-gpu-oc-ctl", ["set", "--min", "1550M", "--max", "1700M", "--governor", "performance"], env)
            self.assertEqual(set_ok.returncode, 0, set_ok.stderr)
            df = sysfs / "class/devfreq/3d00000.gpu"
            self.assertEqual((df / "min_freq").read_text().strip(), "1550000000")
            self.assertEqual((df / "max_freq").read_text().strip(), "1700000000")
            self.assertEqual((df / "governor").read_text().strip(), "performance")

            # Thermal > 95 C triggers abort back to <= 1350 MHz and non-performance governor
            (sysfs / "class/thermal/thermal_zone1/temp").write_text("96500\n", encoding="utf-8")
            wd = self._run_tool("sgl-gpu-oc-ctl", ["watchdog", "--once"], env)
            self.assertEqual(wd.returncode, 1)
            self.assertLessEqual(int((df / "max_freq").read_text().strip()), 1_350_000_000)
            self.assertEqual((df / "governor").read_text().strip(), "msm-adreno-tz")

            # Refuses >1350 MHz set while thermal guard is active
            refused = self._run_tool("sgl-gpu-oc-ctl", ["set", "--max", "1850M"], env)
            self.assertNotEqual(refused.returncode, 0)

            # bench-guard restores baseline after command finishes
            (sysfs / "class/thermal/thermal_zone1/temp").write_text("58000\n", encoding="utf-8")
            bg = self._run_tool("sgl-gpu-oc-ctl", ["bench-guard", "--min", "1550M", "--max", "1850M", "--", "true"], env)
            self.assertEqual(bg.returncode, 0, bg.stderr)
            self.assertEqual((df / "max_freq").read_text().strip(), "1350000000")

    def test_tuning_cli_hardening_guards(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sysfs, state = self._setup_mock_sysfs(root, temp_mc=60_000)
            state.mkdir(parents=True)
            keep_file = state / "unrelated.txt"
            keep_file.write_text("keep-me\n", encoding="utf-8")
            env = {"SGL_SYSFS_ROOT": str(sysfs), "SGL_STATE_DIR": str(state)}

            # Missing option value must fail immediately (never infinite-loop on shift 2)
            for script, args in (
                ("sgl-cpu-turbo", ["enable", "--threshold-mc"]),
                ("sgl-cpu-turbo", ["watchdog", "--interval"]),
                ("sgl-gpu-oc-ctl", ["set", "--max"]),
                ("sgl-gpu-oc-ctl", ["watchdog", "--threshold-mc"]),
                ("sgl-gpu-oc-ctl", ["bench-guard", "--governor"]),
            ):
                res = self._run_tool(script, args, env)
                self.assertNotEqual(res.returncode, 0, f"{script} {args} unexpectedly succeeded")
                self.assertIn("Missing value", res.stderr)

            # Leading-zero decimal values must not trigger bash octal errors
            octal_ok = self._run_tool("sgl-cpu-turbo", ["watchdog", "--threshold-mc", "095000", "--once"], env)
            self.assertEqual(octal_ok.returncode, 0, octal_ok.stderr)

            # Invalid --interval on enable --watch must not mutate boost=1 before failing
            bad_int = self._run_tool("sgl-cpu-turbo", ["enable", "--watch", "--interval", "bad"], env)
            self.assertNotEqual(bad_int.returncode, 0)
            self.assertEqual((sysfs / "devices/system/cpu/cpufreq/boost").read_text().strip(), "0")

            # Add policy10 to test numeric sorting without GNU sort -V
            p10 = sysfs / "devices/system/cpu/cpufreq/policy10"
            (p10 / "schedutil").mkdir(parents=True)
            (p10 / "related_cpus").write_text("10\n", encoding="utf-8")
            (p10 / "scaling_available_governors").write_text("schedutil performance\n", encoding="utf-8")
            (p10 / "scaling_governor").write_text("schedutil\n", encoding="utf-8")
            (p10 / "cpuinfo_min_freq").write_text("1000000\n", encoding="utf-8")
            (p10 / "cpuinfo_max_freq").write_text("4030000\n", encoding="utf-8")
            (p10 / "scaling_min_freq").write_text("1000000\n", encoding="utf-8")
            (p10 / "scaling_cur_freq").write_text("2000000\n", encoding="utf-8")
            (p10 / "scaling_max_freq").write_text("4030000\n", encoding="utf-8")
            (p10 / "schedutil/rate_limit_us").write_text("2000\n", encoding="utf-8")
            st = self._run_tool("sgl-cpu-turbo", ["status"], env)
            self.assertEqual(st.returncode, 0, st.stderr)
            self.assertLess(st.stdout.index("cpus: 6-11"), st.stdout.index("cpus: 10"))

            # stock / reset must NOT rm -rf unrelated files inside SGL_STATE_DIR
            self.assertEqual(self._run_tool("sgl-cpu-turbo", ["enable"], env).returncode, 0)
            self.assertEqual(self._run_tool("sgl-cpu-turbo", ["stock"], env).returncode, 0)
            self.assertTrue(keep_file.is_file())

            # bench-guard must reject min > max before mutating governor
            bg_bad = self._run_tool("sgl-gpu-oc-ctl", ["bench-guard", "--min", "1850M", "--max", "1550M", "--governor", "performance", "--", "true"], env)
            self.assertNotEqual(bg_bad.returncode, 0)
            self.assertEqual((sysfs / "class/devfreq/3d00000.gpu/governor").read_text().strip(), "msm-adreno-tz")

            # Fail-closed when zero readable thermal sensors exist
            for z in (sysfs / "class/thermal").glob("thermal_zone*"):
                shutil.rmtree(z)
            self.assertNotEqual(self._run_tool("sgl-cpu-turbo", ["enable"], env).returncode, 0)
            self.assertNotEqual(self._run_tool("sgl-cpu-turbo", ["watchdog", "--once"], env).returncode, 0)
            self.assertNotEqual(self._run_tool("sgl-gpu-oc-ctl", ["set", "--max", "1850M"], env).returncode, 0)
            self.assertNotEqual(self._run_tool("sgl-gpu-oc-ctl", ["watchdog", "--once"], env).returncode, 0)


if __name__ == "__main__":
    unittest.main()
