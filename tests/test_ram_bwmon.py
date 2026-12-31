"""Tests for RAM/BWMON kernel config, DT overlays, audit, sgl-mem-tune, and sgl-mem-bench."""

from __future__ import annotations

import json
import os
from pathlib import Path
import py_compile
import runpy
import shutil
import struct
import subprocess as sp
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
OVERLAYS = ROOT / "hardware" / "overlays"
TUNING = ROOT / "host" / "tuning"
BENCH = ROOT / "host" / "bench"
BASE_DTS = ROOT / "hardware" / "glymur-lenovo-yoga-slim7x.dts"

SWARM_ROOT = ROOT.parents[1] if len(ROOT.parents) >= 2 else Path("/")
TOOLS_ROOT = SWARM_ROOT / "tools" / "root"
UPSTREAM_V74 = SWARM_ROOT / "upstream-ref" / "v7.4"

# Valid 12-level upstream glymur.dtsi cpu_bwmon_opp_table values (kB/s).
UPSTREAM_OPPS = (
    800_000,
    2_188_800,
    5_414_400,
    6_220_800,
    6_835_200,
    8_371_200,
    10_944_000,
    12_748_800,
    14_745_600,
    16_896_000,
    19_046_400,
    21_332_000,
)


def _tool_env() -> dict[str, str]:
    env = os.environ.copy()
    if TOOLS_ROOT.is_dir():
        extra_bin = f"{TOOLS_ROOT}/usr/bin:{TOOLS_ROOT}/bin"
        env["PATH"] = f"{extra_bin}:{env.get('PATH', '')}"
        extra_ld = f"{TOOLS_ROOT}/usr/lib/x86_64-linux-gnu:{TOOLS_ROOT}/usr/lib"
        ld = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = f"{extra_ld}:{ld}" if ld else extra_ld
    return env


def _has_dt_toolchain() -> bool:
    env = _tool_env()
    path = env.get("PATH", "")
    return (
        UPSTREAM_V74.is_dir()
        and all(shutil.which(cmd, path=path) for cmd in ("cpp-13", "dtc", "fdtoverlay"))
    )


def _pad4(data: bytes) -> bytes:
    rem = len(data) % 4
    return data if rem == 0 else data + (b"\x00" * (4 - rem))


def _build_fdt(node: tuple[str, dict[str, bytes], list]) -> bytes:
    """Serialize a minimal FDT v17 blob from nested (name, props, children) tuples."""
    strings = bytearray()
    string_offsets: dict[str, int] = {}
    struct_buf = bytearray()

    def intern(name: str) -> int:
        if name not in string_offsets:
            string_offsets[name] = len(strings)
            strings.extend(name.encode("ascii") + b"\x00")
        return string_offsets[name]

    def emit_node(item: tuple[str, dict[str, bytes], list]) -> None:
        name, props, children = item
        struct_buf.extend(struct.pack(">I", 1))
        struct_buf.extend(_pad4(name.encode("ascii") + b"\x00"))
        for key, val in props.items():
            off = intern(key)
            struct_buf.extend(struct.pack(">III", 3, len(val), off))
            struct_buf.extend(_pad4(val))
        for child in children:
            emit_node(child)
        struct_buf.extend(struct.pack(">I", 2))

    emit_node(node)
    struct_buf.extend(struct.pack(">I", 9))

    header_size = 40
    mem_rsv_size = 16  # single empty terminator entry
    off_mem_rsvmap = header_size
    off_dt_struct = off_mem_rsvmap + mem_rsv_size
    off_dt_strings = off_dt_struct + len(struct_buf)
    totalsize = off_dt_strings + len(strings)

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
        len(strings),
        len(struct_buf),
    )
    return header + (b"\x00" * mem_rsv_size) + bytes(struct_buf) + bytes(strings)


def _make_mahua_bwmon_fdt(
    *,
    opps: tuple[int, ...] = UPSTREAM_OPPS,
    disabled_indices: set[int] | None = None,
    include_cluster0: bool = True,
    include_cluster1: bool = True,
    include_cluster2: bool = False,
) -> bytes:
    disabled_indices = disabled_indices or set()
    opp_phandle = 0x42
    opp_children = []
    for idx, kbps in enumerate(opps):
        props: dict[str, bytes] = {"opp-peak-kBps": struct.pack(">I", kbps)}
        if idx in disabled_indices:
            props["status"] = b"disabled\0"
        opp_children.append((f"opp-{idx}", props, []))

    opp_table = (
        "opp-table",
        {
            "compatible": b"operating-points-v2\0",
            "phandle": struct.pack(">I", opp_phandle),
        },
        opp_children,
    )

    soc_children = []
    if include_cluster0:
        soc_children.append((
            "pmu@100c400",
            {
                "compatible": b"qcom,glymur-cpu-bwmon\0qcom,sdm845-bwmon\0",
                "reg": struct.pack(">QQ", 0x0100C400, 0x600),
                "interrupts": struct.pack(">3I", 0, 903, 4),
                "interconnects": struct.pack(">6I", 10, 1, 3, 11, 2, 3),
                "operating-points-v2": struct.pack(">I", opp_phandle),
            },
            [opp_table],
        ))
    if include_cluster1:
        soc_children.append((
            "pmu@100d400",
            {
                "compatible": b"qcom,glymur-cpu-bwmon\0qcom,sdm845-bwmon\0",
                "reg": struct.pack(">QQ", 0x0100D400, 0x600),
                "interrupts": struct.pack(">3I", 0, 901, 4),
                "interconnects": struct.pack(">6I", 10, 1, 3, 11, 2, 3),
                "operating-points-v2": struct.pack(">I", opp_phandle),
            },
            [],
        ))
    if include_cluster2:
        soc_children.append((
            "pmu@100e400",
            {
                "compatible": b"qcom,glymur-cpu-bwmon\0qcom,sdm845-bwmon\0",
                "reg": struct.pack(">QQ", 0x0100E400, 0x600),
                "interrupts": struct.pack(">3I", 0, 902, 4),
                "interconnects": struct.pack(">6I", 10, 1, 3, 11, 2, 3),
                "operating-points-v2": struct.pack(">I", opp_phandle),
            },
            [],
        ))

    root = (
        "",
        {"compatible": b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0"},
        [("soc@0", {}, soc_children)],
    )
    return _build_fdt(root)


class ConfigAndKasConsistencyTests(unittest.TestCase):
    def test_kernel_symbols_and_fragment_match(self):
        syms = [
            ln.strip()
            for ln in (ROOT / "kernel" / "ram-bwmon.txt").read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        cfg = (
            ROOT / "meta-sgl-lenovo-glymur" / "recipes-kernel" / "linux" / "files" / "yoga-83qr-ram-bwmon.cfg"
        ).read_text(encoding="utf-8")
        cfg_lines = {ln.strip() for ln in cfg.splitlines() if ln.strip() and not ln.strip().startswith("#")}
        self.assertIn("# CONFIG_MODULES is not set", cfg)
        for line in cfg_lines:
            self.assertFalse(line.endswith("=m"), f"Modular symbol forbidden: {line}")
        for sym in syms:
            self.assertIn(f"CONFIG_{sym}=y", cfg_lines, f"Missing CONFIG_{sym}=y in yoga-83qr-ram-bwmon.cfg")

    def test_kas_profile_references_valid_paths(self):
        kas_text = (ROOT / "kas" / "yoga-83qr-ram-bwmon.yml").read_text(encoding="utf-8")
        self.assertIn('SGL_RAM_BWMON_PROFILE = "1"', kas_text)
        self.assertIn("meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-ram-bwmon.cfg", kas_text)
        self.assertIn("hardware/overlays/yoga-83qr-bwmon-perf.dtso", kas_text)
        self.assertTrue((ROOT / "hardware" / "overlays" / "yoga-83qr-bwmon-perf.dtso").is_file())
        self.assertTrue((ROOT / "hardware" / "overlays" / "yoga-83qr-bwmon-max-floor.dtso").is_file())

    def test_sysctl_conf_syntax_and_values(self):
        conf = (TUNING / "90-sgl-vm-perf.conf").read_text(encoding="utf-8")
        parsed: dict[str, str] = {}
        for raw in conf.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            self.assertIn("=", line, f"Malformed sysctl line: {line}")
            k, v = (part.strip() for part in line.split("=", 1))
            parsed[k] = v
        expected = {
            "vm.swappiness": "100",
            "vm.page-cluster": "0",
            "vm.watermark_boost_factor": "0",
            "vm.watermark_scale_factor": "125",
            "vm.dirty_background_ratio": "5",
            "vm.dirty_ratio": "15",
            "vm.vfs_cache_pressure": "50",
            "vm.min_free_kbytes": "131072",
            "vm.compaction_proactiveness": "20",
        }
        self.assertEqual(parsed, expected)


class RamBwmonAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        py_compile.compile(str(SCRIPTS / "ram-bwmon-audit.py"), doraise=True)
        cls.audit_mod = runpy.run_path(str(SCRIPTS / "ram-bwmon-audit.py"))

    def test_synthetic_valid_and_high_floor_dtbs(self):
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            perf_dtb = tdir / "perf.dtb"
            perf_dtb.write_bytes(_make_mahua_bwmon_fdt())
            report = self.audit_mod["audit_dtb"](perf_dtb)
            self.assertEqual(report["floor_kbps"], 800_000)
            self.assertEqual(report["ceiling_kbps"], 21_332_000)
            self.assertEqual(len(report["opp_table"]["active_kbps"]), 12)
            self.assertTrue(report["cluster2_absent"])

            max_floor_dtb = tdir / "max-floor.dtb"
            max_floor_dtb.write_bytes(_make_mahua_bwmon_fdt(disabled_indices={0, 1, 2}))
            with self.assertRaises(ValueError):
                self.audit_mod["audit_dtb"](perf_dtb, min_floor_kbps=6_220_800)
            hi = self.audit_mod["audit_dtb"](max_floor_dtb, min_floor_kbps=6_220_800)
            self.assertEqual(hi["floor_kbps"], 6_220_800)
            self.assertEqual(hi["opp_table"]["disabled_kbps"], [800_000, 2_188_800, 5_414_400])

            proc = sp.run(
                [sys.executable, str(SCRIPTS / "ram-bwmon-audit.py"), str(max_floor_dtb),
                 "--min-floor-kbps", "6220800", "--json"],
                capture_output=True, text=True, check=True,
            )
            cli_json = json.loads(proc.stdout)
            self.assertEqual(cli_json["floor_kbps"], 6_220_800)

    def test_synthetic_rejects_cluster2_missing_cluster_and_bad_opps(self):
        bad_cases = {
            "missing_cluster0": _make_mahua_bwmon_fdt(include_cluster0=False),
            "missing_cluster1": _make_mahua_bwmon_fdt(include_cluster1=False),
            "cluster2_present": _make_mahua_bwmon_fdt(include_cluster2=True),
            "non_monotonic_opp": _make_mahua_bwmon_fdt(opps=(2_188_800, 800_000, 21_332_000)),
            "duplicate_opp": _make_mahua_bwmon_fdt(opps=(800_000, 800_000, 21_332_000)),
            "threshold_overflow": _make_mahua_bwmon_fdt(opps=(800_000, 70_000_000)),
            "truncated_blob": b"\xd0\x0d\xfe\xed\x00\x00",
        }
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            for label, blob in bad_cases.items():
                with self.subTest(case=label):
                    p = tdir / f"{label}.dtb"
                    p.write_bytes(blob)
                    with self.assertRaises(ValueError):
                        self.audit_mod["audit_dtb"](p)
                    rc = sp.run(
                        [sys.executable, str(SCRIPTS / "ram-bwmon-audit.py"), str(p)],
                        capture_output=True, text=True,
                    ).returncode
                    self.assertNotEqual(rc, 0)


@unittest.skipUnless(_has_dt_toolchain(), "Requires cpp-13, dtc, fdtoverlay, and upstream-ref/v7.4")
class BwmonOverlayIntegrationTests(unittest.TestCase):
    @staticmethod
    def _compile_dts(src: Path, out: Path, *, is_overlay: bool, env: dict[str, str]) -> None:
        qcom = UPSTREAM_V74 / "arch/arm64/boot/dts/qcom"
        inc = UPSTREAM_V74 / "include"
        pp = out.with_suffix(".pp")
        sp.run(
            [
                "cpp-13", "-nostdinc",
                "-I", str(src.parent),
                "-I", str(ROOT / "hardware"),
                "-I", str(qcom),
                "-I", str(inc),
                "-undef", "-D__DTS__", "-x", "assembler-with-cpp",
                str(src), "-o", str(pp),
            ],
            env=env, check=True, capture_output=True, text=True,
        )
        dtc_cmd = ["dtc", "-I", "dts", "-O", "dtb", "-@", "-i", str(qcom), "-i", str(src.parent)]
        if not is_overlay:
            dtc_cmd += ["-b", "0"]
        dtc_cmd += ["-o", str(out), str(pp)]
        sp.run(dtc_cmd, env=env, check=True, capture_output=True, text=True)

    def test_dtc_fdtoverlay_and_audit_both_overlays(self):
        env = _tool_env()
        mahua_mod = runpy.run_path(str(SCRIPTS / "mahua.py"))
        audit12 = runpy.run_path(str(SCRIPTS / "audit-v12.py"))

        with tempfile.TemporaryDirectory(prefix="sgl_bwmon_dt_") as td:
            tdir = Path(td)
            base_dts = tdir / "mahua-base.dts"
            base_dtb = tdir / "mahua-base.dtb"
            base_dts.write_text(mahua_mod["adapt"](BASE_DTS.read_text(encoding="utf-8")), encoding="utf-8")
            self._compile_dts(base_dts, base_dtb, is_overlay=False, env=env)

            # 1. Performance overlay: 12 active OPPs, floor 800000, ceiling 21332000
            perf_dtbo = tdir / "perf.dtbo"
            perf_merged = tdir / "merged-perf.dtb"
            self._compile_dts(OVERLAYS / "yoga-83qr-bwmon-perf.dtso", perf_dtbo, is_overlay=True, env=env)
            sp.run(
                ["fdtoverlay", "-i", str(base_dtb), "-o", str(perf_merged), str(perf_dtbo)],
                env=env, check=True, capture_output=True, text=True,
            )
            perf_strict = sp.run(
                [sys.executable, str(SCRIPTS / "ram-bwmon-audit.py"), str(perf_merged),
                 "--strict-yoga"],
                env=env, check=True, capture_output=True, text=True,
            )
            self.assertIn("Mahua CPU map and GPIO reservations verified", perf_strict.stdout)
            self.assertIn("Mahua BWMON DTB OK", perf_strict.stdout)

            perf_res = sp.run(
                [sys.executable, str(SCRIPTS / "ram-bwmon-audit.py"), str(perf_merged),
                 "--json"],
                env=env, check=True, capture_output=True, text=True,
            )
            perf_report = json.loads(perf_res.stdout)
            self.assertEqual(perf_report["floor_kbps"], 800_000)
            self.assertEqual(perf_report["ceiling_kbps"], 21_332_000)
            self.assertEqual(len(perf_report["opp_table"]["active_kbps"]), 12)
            self.assertEqual(perf_report["opp_table"]["disabled_kbps"], [])
            self.assertTrue(perf_report["cluster2_absent"])
            audit12["audit"](audit12["nodes"](perf_merged.read_bytes()))

            # 2. High-floor overlay: 9 active OPPs, floor 6220800, 3 disabled OPPs
            hi_dtbo = tdir / "max-floor.dtbo"
            hi_merged = tdir / "merged-max-floor.dtb"
            self._compile_dts(OVERLAYS / "yoga-83qr-bwmon-max-floor.dtso", hi_dtbo, is_overlay=True, env=env)
            sp.run(
                ["fdtoverlay", "-i", str(base_dtb), "-o", str(hi_merged), str(hi_dtbo)],
                env=env, check=True, capture_output=True, text=True,
            )
            hi_strict = sp.run(
                [sys.executable, str(SCRIPTS / "ram-bwmon-audit.py"), str(hi_merged),
                 "--strict-yoga", "--min-floor-kbps", "6220800"],
                env=env, check=True, capture_output=True, text=True,
            )
            self.assertIn("Mahua CPU map and GPIO reservations verified", hi_strict.stdout)
            self.assertIn("Mahua BWMON DTB OK", hi_strict.stdout)

            hi_res = sp.run(
                [sys.executable, str(SCRIPTS / "ram-bwmon-audit.py"), str(hi_merged),
                 "--min-floor-kbps", "6220800", "--json"],
                env=env, check=True, capture_output=True, text=True,
            )
            hi_report = json.loads(hi_res.stdout)
            self.assertEqual(hi_report["floor_kbps"], 6_220_800)
            self.assertEqual(hi_report["ceiling_kbps"], 21_332_000)
            self.assertEqual(len(hi_report["opp_table"]["active_kbps"]), 9)
            self.assertEqual(hi_report["opp_table"]["disabled_kbps"], [800_000, 2_188_800, 5_414_400])
            self.assertTrue(hi_report["cluster2_absent"])
            audit12["audit"](audit12["nodes"](hi_merged.read_bytes()))

            too_strict = sp.run(
                [sys.executable, str(SCRIPTS / "ram-bwmon-audit.py"), str(hi_merged),
                 "--min-floor-kbps", "6835200"],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(too_strict.returncode, 0)


@unittest.skipUnless(os.name == "posix", "Requires POSIX sh")
class MemTuneTests(unittest.TestCase):
    SCRIPT = TUNING / "sgl-mem-tune"

    def _create_mock_env(self, root: Path) -> dict[str, str]:
        sysfs = root / "sys"
        procfs = root / "proc"
        devfs = root / "dev"
        state_dir = root / "state"
        for d in (
            sysfs / "kernel/mm/transparent_hugepage",
            sysfs / "kernel/mm/lru_gen",
            sysfs / "block/zram0",
            sysfs / "class/devfreq/bwmon-ddr",
            sysfs / "bus/platform/drivers/qcom-bwmon/100c400.pmu",
            sysfs / "bus/platform/drivers/qcom-bwmon/100d400.pmu",
            sysfs / "firmware/devicetree/base/soc@0/pmu@100c400",
            sysfs / "firmware/devicetree/base/soc@0/pmu@100d400",
            procfs / "sys/vm",
            devfs,
        ):
            d.mkdir(parents=True, exist_ok=True)

        (procfs / "meminfo").write_text("MemTotal:       33554432 kB\n", encoding="utf-8")
        (procfs / "swaps").write_text("Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n", encoding="utf-8")
        vm_defaults = {
            "swappiness": "60",
            "page-cluster": "3",
            "watermark_boost_factor": "15000",
            "watermark_scale_factor": "10",
            "dirty_background_ratio": "10",
            "dirty_ratio": "20",
            "vfs_cache_pressure": "100",
            "min_free_kbytes": "67584",
            "compaction_proactiveness": "20",
        }
        for k, v in vm_defaults.items():
            (procfs / "sys/vm" / k).write_text(v + "\n", encoding="utf-8")

        (sysfs / "kernel/mm/transparent_hugepage/enabled").write_text("always [madvise] never\n", encoding="utf-8")
        (sysfs / "kernel/mm/transparent_hugepage/defrag").write_text(
            "always defer [defer+madvise] madvise never\n", encoding="utf-8"
        )
        (sysfs / "kernel/mm/transparent_hugepage/shmem_enabled").write_text(
            "always within_size advise [never] deny force\n", encoding="utf-8"
        )
        (sysfs / "kernel/mm/lru_gen/enabled").write_text("0x0007\n", encoding="utf-8")

        (sysfs / "block/zram0/comp_algorithm").write_text("lzo [lz4] zstd\n", encoding="utf-8")
        (sysfs / "block/zram0/disksize").write_text("0\n", encoding="utf-8")
        (sysfs / "block/zram0/reset").write_text("0\n", encoding="utf-8")

        (sysfs / "class/devfreq/bwmon-ddr/governor").write_text("simple_ondemand\n", encoding="utf-8")
        (sysfs / "class/devfreq/bwmon-ddr/available_governors").write_text(
            "simple_ondemand performance userspace\n", encoding="utf-8"
        )
        (sysfs / "class/devfreq/bwmon-ddr/cur_freq").write_text("1094400000\n", encoding="utf-8")

        (sysfs / "firmware/devicetree/base/compatible").write_bytes(b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0")
        (sysfs / "firmware/devicetree/base/soc@0/pmu@100c400/status").write_bytes(b"okay\0")
        (sysfs / "firmware/devicetree/base/soc@0/pmu@100d400/status").write_bytes(b"okay\0")

        env = os.environ.copy()
        env.update({
            "SGL_MEM_SYSFS": str(sysfs),
            "SGL_MEM_PROCFS": str(procfs),
            "SGL_MEM_DEV": str(devfs),
            "SGL_MEM_STATE_DIR": str(state_dir),
        })
        return env

    def test_shell_syntax_and_help(self):
        sp.run(["sh", "-n", str(self.SCRIPT)], check=True)
        if shutil.which("bash"):
            sp.run(["bash", "-n", str(self.SCRIPT)], check=True)
        res = sp.run(["sh", str(self.SCRIPT), "--help"], check=True, capture_output=True, text=True)
        self.assertIn("--profile", res.stdout)
        self.assertIn("--dry-run", res.stdout)

    def test_invalid_arguments_rejected(self):
        for bad_args in (
            ["--profile", "bogus"],
            ["--profile", "balanced", "--zram-algo", "gzip"],
            ["--profile", "balanced", "--zram-size-pct", "90"],
            ["--profile", "balanced", "--zram-size-pct", "0"],
        ):
            with self.subTest(args=bad_args):
                res = sp.run(["sh", str(self.SCRIPT), *bad_args], capture_output=True, text=True)
                self.assertNotEqual(res.returncode, 0)

    def test_dry_run_status_and_mock_apply_revert(self):
        with tempfile.TemporaryDirectory(prefix="sgl_mem_tune_") as td:
            root = Path(td)
            env = self._create_mock_env(root)

            # Status reports BWMON DT, ZRAM, THP, and VM knobs
            st = sp.run(
                ["sh", str(self.SCRIPT), "--profile", "status"],
                env=env, check=True, capture_output=True, text=True,
            )
            self.assertIn("dt pmu@100c400:  okay", st.stdout)
            self.assertIn("dt pmu@100d400:  okay", st.stdout)
            self.assertIn("dt pmu@100e400:  absent", st.stdout)
            self.assertIn("qcom-bwmon drv: bound (100c400.pmu 100d400.pmu)", st.stdout)
            self.assertIn("vm.swappiness = 60", st.stdout)

            # Dry-run leaves mock sysfs/procfs/state untouched
            dr = sp.run(
                ["sh", str(self.SCRIPT), "--profile", "max-bw", "--dry-run",
                 "--zram-algo", "lz4", "--zram-size-pct", "25"],
                env=env, check=True, capture_output=True, text=True,
            )
            self.assertIn("[dry-run]", dr.stdout)
            self.assertIn("algo=lz4", dr.stdout)
            self.assertEqual((root / "proc/sys/vm/swappiness").read_text(encoding="utf-8").strip(), "60")
            self.assertEqual((root / "sys/class/devfreq/bwmon-ddr/governor").read_text(encoding="utf-8").strip(),
                             "simple_ondemand")
            self.assertFalse((root / "state/saved.env").exists())

            # Live apply against mock sysfs/procfs updates sysctls, THP, devfreq, and saves state
            sp.run(
                ["sh", str(self.SCRIPT), "--profile", "max-bw"],
                env=env, check=True, capture_output=True, text=True,
            )
            self.assertEqual((root / "proc/sys/vm/swappiness").read_text(encoding="utf-8").strip(), "60")
            self.assertEqual((root / "proc/sys/vm/min_free_kbytes").read_text(encoding="utf-8").strip(), "262144")
            self.assertEqual((root / "sys/kernel/mm/transparent_hugepage/enabled").read_text(encoding="utf-8").strip(),
                             "always")
            self.assertEqual((root / "sys/class/devfreq/bwmon-ddr/governor").read_text(encoding="utf-8").strip(),
                             "performance")
            self.assertEqual((root / "state/active_profile").read_text(encoding="utf-8").strip(), "max-bw")

            # Balanced apply updates swappiness to 100 while preserving original saved.env
            sp.run(
                ["sh", str(self.SCRIPT), "--profile", "balanced"],
                env=env, check=True, capture_output=True, text=True,
            )
            self.assertEqual((root / "proc/sys/vm/swappiness").read_text(encoding="utf-8").strip(), "100")
            self.assertEqual((root / "proc/sys/vm/page-cluster").read_text(encoding="utf-8").strip(), "0")

            # Revert restores pre-tuning values and cleans state files
            sp.run(
                ["sh", str(self.SCRIPT), "--profile", "revert"],
                env=env, check=True, capture_output=True, text=True,
            )
            self.assertEqual((root / "proc/sys/vm/page-cluster").read_text(encoding="utf-8").strip(), "3")
            self.assertEqual((root / "proc/sys/vm/min_free_kbytes").read_text(encoding="utf-8").strip(), "67584")
            self.assertEqual((root / "sys/class/devfreq/bwmon-ddr/governor").read_text(encoding="utf-8").strip(),
                             "simple_ondemand")
            self.assertFalse((root / "state/saved.env").exists())
            self.assertFalse((root / "state/active_profile").exists())

    def test_apply_and_revert_preserve_state_on_write_error(self):
        with tempfile.TemporaryDirectory(prefix="sgl_mem_tune_err_") as td:
            root = Path(td)
            env = self._create_mock_env(root)
            swappiness = root / "proc/sys/vm/swappiness"
            swappiness.chmod(0o444)
            try:
                bad_apply = sp.run(
                    ["sh", str(self.SCRIPT), "--profile", "balanced"],
                    env=env, capture_output=True, text=True,
                )
                self.assertNotEqual(bad_apply.returncode, 0)
                self.assertFalse((root / "state/active_profile").exists())
                self.assertTrue((root / "state/saved.env").exists())
            finally:
                swappiness.chmod(0o644)

            sp.run(
                ["sh", str(self.SCRIPT), "--profile", "balanced"],
                env=env, check=True, capture_output=True, text=True,
            )
            swappiness.chmod(0o444)
            try:
                bad_revert = sp.run(
                    ["sh", str(self.SCRIPT), "--profile", "revert"],
                    env=env, capture_output=True, text=True,
                )
                self.assertNotEqual(bad_revert.returncode, 0)
                self.assertTrue((root / "state/saved.env").exists())
            finally:
                swappiness.chmod(0o644)

            sp.run(
                ["sh", str(self.SCRIPT), "--profile", "revert"],
                env=env, check=True, capture_output=True, text=True,
            )
            self.assertEqual(swappiness.read_text(encoding="utf-8").strip(), "60")
            self.assertFalse((root / "state/saved.env").exists())
            self.assertFalse((root / "state/active_profile").exists())


class MemBenchTests(unittest.TestCase):
    SCRIPT = BENCH / "sgl-mem-bench"

    def test_python_syntax_and_quick_python_run(self):
        py_compile.compile(str(self.SCRIPT), doraise=True)
        with tempfile.TemporaryDirectory(prefix="sgl_mem_bench_test_") as td:
            out_json = Path(td) / "bench.json"
            res = sp.run(
                [
                    sys.executable, str(self.SCRIPT),
                    "--engine", "python",
                    "--size-mb", "0.25",
                    "--chase-mb", "0.25",
                    "--chase-steps", "2000",
                    "--iterations", "2",
                    "--warmup", "1",
                    "--threads", "2",
                    "--output", str(out_json),
                ],
                check=True, capture_output=True, text=True,
            )
            data = json.loads(res.stdout)
            self.assertEqual(data, json.loads(out_json.read_text(encoding="utf-8")))
            self.assertEqual(data["schema_version"], 1)
            self.assertEqual(data["config"]["engine"], "python-stdlib")
            self.assertEqual(data["config"]["threads"], 2)
            for kernel in ("copy_libc", "copy", "scale", "add", "triad"):
                self.assertIn(kernel, data["stream"])
                self.assertGreater(data["stream"][kernel]["best_gbps"], 0.0)
                self.assertGreater(data["stream"][kernel]["median_gbps"], 0.0)
            self.assertGreater(data["pointer_chase"]["latency_ns"], 0.0)
            self.assertEqual(data["pointer_chase"]["steps"], 2000)
            self.assertIn("bwmon_dt", data["tuning_state"])

    def test_text_and_compact_modes_and_c_engine_probe(self):
        txt_res = sp.run(
            [
                sys.executable, str(self.SCRIPT),
                "--engine", "python",
                "--size-mb", "0.125",
                "--chase-mb", "0.125",
                "--chase-steps", "500",
                "--iterations", "1",
                "--warmup", "0",
                "--threads", "1",
                "--text",
            ],
            check=True, capture_output=True, text=True,
        )
        self.assertIn("sgl-mem-bench (python-stdlib", txt_res.stdout)
        self.assertIn("stream.copy_libc", txt_res.stdout)
        self.assertIn("pointer_chase", txt_res.stdout)

        compact_res = sp.run(
            [
                sys.executable, str(self.SCRIPT),
                "--engine", "python",
                "--size-mb", "0.125",
                "--chase-mb", "0.125",
                "--chase-steps", "500",
                "--iterations", "1",
                "--warmup", "0",
                "--compact",
            ],
            check=True, capture_output=True, text=True,
        )
        self.assertEqual(len(compact_res.stdout.strip().splitlines()), 1)
        self.assertEqual(json.loads(compact_res.stdout)["schema_version"], 1)

        has_cc = any(shutil.which(c) for c in ("cc", "gcc", "clang"))
        if has_cc:
            c_res = sp.run(
                [
                    sys.executable, str(self.SCRIPT),
                    "--engine", "c",
                    "--size-mb", "0.25",
                    "--chase-mb", "0.25",
                    "--chase-steps", "2000",
                    "--iterations", "1",
                    "--warmup", "1",
                    "--threads", "2",
                ],
                check=True, capture_output=True, text=True,
            )
            self.assertEqual(json.loads(c_res.stdout)["config"]["engine"], "c-native")
        else:
            no_cc = sp.run(
                [sys.executable, str(self.SCRIPT), "--engine", "c"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(no_cc.returncode, 0)
            self.assertIn("no C compiler", no_cc.stderr)

    def test_collect_telemetry_qcom_bwmon_driver(self):
        with tempfile.TemporaryDirectory(prefix="sgl_mem_bench_tel_") as td:
            root = Path(td)
            sysfs = root / "sys"
            procfs = root / "proc"
            (sysfs / "bus/platform/drivers/qcom-bwmon/100c400.pmu").mkdir(parents=True)
            (sysfs / "bus/platform/drivers/qcom-bwmon/100d400.pmu").mkdir(parents=True)
            (sysfs / "firmware/devicetree/base/soc@0/pmu@100c400").mkdir(parents=True)
            (sysfs / "firmware/devicetree/base/soc@0/pmu@100d400").mkdir(parents=True)
            (sysfs / "firmware/devicetree/base/soc@0/pmu@100c400/status").write_bytes(b"okay\0")
            (sysfs / "firmware/devicetree/base/soc@0/pmu@100d400/status").write_bytes(b"okay\0")
            (sysfs / "firmware/devicetree/base/compatible").write_bytes(b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0")
            (procfs / "sys/vm").mkdir(parents=True)
            (procfs / "meminfo").write_text("MemTotal:       33554432 kB\n", encoding="utf-8")

            from importlib.machinery import SourceFileLoader
            from importlib.util import module_from_spec, spec_from_loader
            loader = SourceFileLoader("sgl_mem_bench_mod", str(self.SCRIPT))
            spec = spec_from_loader("sgl_mem_bench_mod", loader)
            mod = module_from_spec(spec)
            loader.exec_module(mod)
            tel = mod.collect_telemetry(sysfs=sysfs, procfs=procfs)
            self.assertEqual(tel["tuning_state"]["icc_bwmon_bound"], ["100c400.pmu", "100d400.pmu"])
            self.assertEqual(tel["tuning_state"]["bwmon_dt"]["pmu@100c400"], "okay")
            self.assertEqual(tel["tuning_state"]["bwmon_dt"]["pmu@100d400"], "okay")
            self.assertEqual(tel["tuning_state"]["bwmon_dt"]["pmu@100e400"], "absent")


if __name__ == "__main__":
    unittest.main()
