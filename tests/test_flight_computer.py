"""Tests for PR #15: SGL Flight Computer Core (DT overlays, Super-DTB composer,
/proc/iomem carveout math, autonomous hysteresis supervisor, SHA-256 flight log
chain, pstore harvester, and Yocto/kas configs). No physical hardware required.
"""
from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
OVERLAYS = ROOT / "hardware/overlays"
HOST_FC = ROOT / "host/flight-computer"


def load_module(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


IOMEM = load_module(SCRIPTS / "sgl-iomem-carveout.py", "sgl_iomem_carveout")
COMPOSER = load_module(SCRIPTS / "sgl-dt-composer.py", "sgl_dt_composer")
COCKPIT = load_module(HOST_FC / "sgl-flight-cockpit", "sgl_flight_cockpit")

SAMPLE_IOMEM = """\
80000000-fffdffff : System RAM
  81400000-814fffff : reserved
  89e00000-8d7fffff : adspslpi
  8d900000-918fffff : cdsp
  92900000-934fffff : video
  95000000-96ffffff : Kernel code
  ffe00000-ffffffff : smem
100000000-87fffffff : System RAM
"""


class FlightComputerConfigTests(unittest.TestCase):
    def test_kernel_symbol_list_and_cfg_sync(self):
        bare = [
            s.strip() for s in (ROOT / "kernel/flight-computer.txt").read_text().splitlines()
            if s.strip() and not s.strip().startswith("#")
        ]
        cfg_syms = []
        for ln in (ROOT / "meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-flight-computer.cfg").read_text().splitlines():
            s = ln.strip()
            if s.startswith("CONFIG_") and s.endswith("=y"):
                cfg_syms.append(s[len("CONFIG_"):-2])
        self.assertEqual(bare, cfg_syms)
        for req in ("CRYPTO_DEV_QCE", "CRYPTO_AES_ARM64_CE_BLK", "PSTORE_RAM", "REED_SOLOMON", "EDAC_QCOM", "CORESIGHT_STM", "ARM_PMUV3"):
            self.assertIn(req, bare)

    def test_kas_profile_and_recipe(self):
        kas = yaml.safe_load((ROOT / "kas/yoga-83qr-flight-computer.yml").read_text())
        self.assertEqual(kas["header"]["version"], 14)
        self.assertIn("kas/yoga-83qr-luks-desktop.yml", kas["header"]["includes"])
        self.assertIn("sgl-flight-computer", kas["local_conf_header"]["yoga_flight_computer"])

        bb = (ROOT / "meta-sgl-lenovo-glymur/recipes-core/sgl-flight-computer/sgl-flight-computer_1.0.bb").read_text()
        self.assertIn('COMPATIBLE_MACHINE = "^yoga-83qr$"', bb)
        self.assertIn('SYSTEMD_AUTO_ENABLE:${PN} = "disable"', bb)

    def test_reference_dts_untouched(self):
        sha = hashlib.sha256((ROOT / "hardware/glymur-lenovo-yoga-slim7x.dts").read_bytes()).hexdigest()
        self.assertEqual(sha, "daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c")


class IomemCarveoutTests(unittest.TestCase):
    def test_valid_carveout_in_clean_gap(self):
        dtb_regions = [
            {"source": "dtb", "name": "video@92900000", "start": 0x92900000, "end": 0x93500000, "size": 0xC00000},
            {"source": "dtb", "name": "smem@ffe00000", "start": 0xFFE00000, "end": 0x100000000, "size": 0x200000},
        ]
        res = IOMEM.validate_carveout(0x94000000, 0x400000, dtb_regions, SAMPLE_IOMEM)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["iomem_checked"])

    def test_rejects_overlap_with_dtb_and_iomem(self):
        dtb_regions = [
            {"source": "dtb", "name": "video@92900000", "start": 0x92900000, "end": 0x93500000, "size": 0xC00000},
        ]
        bad_dtb = IOMEM.validate_carveout(0x93000000, 0x400000, dtb_regions, SAMPLE_IOMEM)
        self.assertFalse(bad_dtb["ok"])
        self.assertTrue(any("video@92900000" in e for e in bad_dtb["errors"]))

        bad_kern = IOMEM.validate_carveout(0x95000000, 0x400000, dtb_regions, SAMPLE_IOMEM)
        self.assertFalse(bad_kern["ok"])
        self.assertTrue(any("Kernel code" in e for e in bad_kern["errors"]))

    def test_rejects_unaligned_and_outside_ram(self):
        bad_align = IOMEM.validate_carveout(0x94001000, 0x400000, [], SAMPLE_IOMEM)
        self.assertFalse(bad_align["ok"])
        bad_ram = IOMEM.validate_carveout(0x70000000, 0x400000, [], SAMPLE_IOMEM)
        self.assertFalse(bad_ram["ok"])

    def test_suggest_safe_base_skips_blocked_regions(self):
        dtb_regions = [
            {"source": "dtb", "name": "ramoops_block", "start": 0x94000000, "end": 0x95000000, "size": 0x1000000},
        ]
        base = IOMEM.suggest_safe_base(0x400000, dtb_regions, SAMPLE_IOMEM)
        self.assertEqual(base, 0x97000000)


class SuperDtbComposerTests(unittest.TestCase):
    def test_detect_overlay_conflicts_catches_high_severity_rail_and_status_clashes(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            ov1 = t / "a.dtso"
            ov2 = t / "b.dtso"
            ov1.write_text('/dts-v1/; /plugin/;\n&pcie6 { status = "disabled"; };\n&usb_0_qmpphy { vdda-phy-supply = <&vreg_l4h_e0>; };\n')
            ov2.write_text('/dts-v1/; /plugin/;\n&pcie6 { status = "okay"; };\n&usb_0_qmpphy { vdda-phy-supply = <&vreg_l3f_e0>; };\n')
            conflicts = COMPOSER.detect_overlay_conflicts([ov1, ov2])
            self.assertEqual(len(conflicts), 2)
            self.assertTrue(all(c["severity"] == "HIGH" for c in conflicts))

    def test_shipped_overlays_have_zero_cross_conflicts(self):
        ov1 = OVERLAYS / "yoga-83qr-flight-telemetry.dtso"
        ov2 = OVERLAYS / "yoga-83qr-blackbox-ramoops.dtso"
        conflicts = COMPOSER.detect_overlay_conflicts([ov1, ov2])
        self.assertEqual(conflicts, [])

    def test_real_multi_overlay_super_dtb_composition_when_dtc_available(self):
        if not (shutil.which("dtc") and shutil.which("fdtoverlay")):
            self.skipTest("dtc/fdtoverlay not on PATH")
        upstream = Path.home() / "sgl-swarm/upstream-ref/v7.4"
        if not (upstream / "arch/arm64/boot/dts/qcom/mahua.dtsi").exists():
            self.skipTest("Linux v7.4 DT headers not staged locally")

        qcom = upstream / "arch/arm64/boot/dts/qcom"
        inc = upstream / "include"
        mahua = runpy.run_path(str(SCRIPTS / "mahua.py"))
        adapted = mahua["adapt"]((ROOT / "hardware/glymur-lenovo-yoga-slim7x.dts").read_text())

        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            base_dts = t / "base.dts"
            base_pp = t / "base.pp"
            base_dtb = t / "base.dtb"
            super_dtb = t / "super.dtb"
            base_dts.write_text(adapted)

            cpp = COMPOSER.find_cpp()
            cpp_cmd = [cpp] + (["-E"] if Path(cpp).name.startswith("gcc") else []) + [
                "-nostdinc", "-I", str(qcom), "-I", str(inc), "-undef", "-D__DTS__",
                "-x", "assembler-with-cpp", str(base_dts), "-o", str(base_pp),
            ]
            subprocess.run(cpp_cmd, check=True, stderr=subprocess.DEVNULL)
            subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-b", "0", "-@", "-i", str(qcom), "-o", str(base_dtb), str(base_pp)], check=True, stderr=subprocess.DEVNULL)

            res = COMPOSER.compose(
                base_dtb,
                [OVERLAYS / "yoga-83qr-flight-telemetry.dtso", OVERLAYS / "yoga-83qr-blackbox-ramoops.dtso"],
                super_dtb,
                [qcom, inc],
            )
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["conflicts"], [])
            self.assertIn("/reserved-memory/ramoops@94000000", res["audit"]["added_nodes"])
            self.assertGreaterEqual(res["audit"]["reserved_memory_regions_verified"], 20)
            self.assertGreater(res["audit"]["thermal_critical_trips_verified"], 10)

            # Verify ramoops carveout non-overlap on the actual composed Super-DTB
            rm = IOMEM.parse_reserved_memory_from_dtb(super_dtb.read_bytes())
            self.assertEqual(IOMEM.find_reserved_memory_overlaps(rm), [])


class AutonomousSupervisorAndChainTests(unittest.TestCase):
    def test_hysteresis_and_predictive_thermal_escalation(self):
        sup = COCKPIT.FlightSupervisor()
        # Tick 0: 70 C nominal
        d0 = sup.evaluate(COCKPIT.build_mock_snapshot(peak_c=70.0), now_s=100.0)
        self.assertEqual(d0["state"], "NOMINAL")

        # Tick 1 (2s later): jumped to 80 C -> dT/dt = +5.0 C/s -> predicted(+5s) = 105 C >= 98 C => SAFE_MODE!
        d1 = sup.evaluate(COCKPIT.build_mock_snapshot(peak_c=80.0), now_s=102.0)
        self.assertEqual(d1["state"], "SAFE_MODE")
        self.assertGreater(d1["dt_dt_c_per_s"], 4.0)

        # Tick 2: settles at 80 C (dT/dt = 0) -> hysteresis holds THERMAL_GUARD (> 76 C exit band)
        d2 = sup.evaluate(COCKPIT.build_mock_snapshot(peak_c=80.0), now_s=104.0)
        self.assertEqual(d2["state"], "THERMAL_GUARD")

        # Tick 3: cools to 74 C (< 76 C exit band) -> returns to NOMINAL
        d3 = sup.evaluate(COCKPIT.build_mock_snapshot(peak_c=74.0), now_s=106.0)
        self.assertEqual(d3["state"], "NOMINAL")

    def test_edac_uncorrected_error_forces_immediate_safe_mode(self):
        sup = COCKPIT.FlightSupervisor()
        d = sup.evaluate(COCKPIT.build_mock_snapshot(peak_c=45.0, battery_pct=95, ue_total=1), now_s=10.0)
        self.assertEqual(d["state"], "SAFE_MODE")
        self.assertTrue(any("EDAC uncorrected" in r for r in d["reasons"]))

    def test_battery_conserve_and_hysteresis(self):
        sup = COCKPIT.FlightSupervisor()
        d1 = sup.evaluate(COCKPIT.build_mock_snapshot(peak_c=48.0, battery_pct=18, ac_online=False), now_s=1.0)
        self.assertEqual(d1["state"], "POWER_CONSERVE")
        d2 = sup.evaluate(COCKPIT.build_mock_snapshot(peak_c=48.0, battery_pct=22, ac_online=False), now_s=2.0)
        self.assertEqual(d2["state"], "POWER_CONSERVE")
        d3 = sup.evaluate(COCKPIT.build_mock_snapshot(peak_c=48.0, battery_pct=22, ac_online=True), now_s=3.0)
        self.assertEqual(d3["state"], "NOMINAL")

    def test_hash_chained_flight_log_detects_tampering(self):
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "chain.jsonl"
            chain = COCKPIT.HashChainedFlightLog(log)
            chain.append("boot", {"state": "NOMINAL"})
            chain.append("tick", {"peak_c": 52.3})
            chain.append("alert", {"state": "THERMAL_GUARD"})
            ok, n, msg = COCKPIT.HashChainedFlightLog.verify(log)
            self.assertTrue(ok, msg)
            self.assertEqual(n, 3)

            # Tamper with record #2
            lines = log.read_text().splitlines()
            lines[1] = lines[1].replace("52.3", "99.9")
            log.write_text("\n".join(lines) + "\n")
            ok2, _, msg2 = COCKPIT.HashChainedFlightLog.verify(log)
            self.assertFalse(ok2)
            self.assertIn("hash mismatch", msg2)

    def test_pstore_harvest_and_tui_mock_cli(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            pstore = t / "pstore"
            arch = t / "archive"
            pstore.mkdir()
            (pstore / "console-ramoops-0").write_bytes(b"[0.000] Booting SGL Mahua\n")
            (pstore / "dmesg-ramoops-0").write_bytes(b"Oops#1 Part1\n")

            res = COCKPIT.harvest_pstore(pstore, arch, remove_source=False)
            self.assertTrue(res["ok"])
            self.assertEqual(res["archived"], 2)
            ok, n, _ = COCKPIT.HashChainedFlightLog.verify(arch / "flight-chain.jsonl")
            self.assertTrue(ok)
            self.assertEqual(n, 1)

            # Run CLI in mock mode
            cli = subprocess.run(
                ["python3", str(HOST_FC / "sgl-flight-cockpit"), "--mode", "mock", "--once"],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("FLIGHT COMPUTER COCKPIT", cli.stdout)
            self.assertIn("NOMINAL", cli.stdout)


if __name__ == "__main__":
    unittest.main()
