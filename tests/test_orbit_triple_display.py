"""Tests for PR #16: Triple USB-C External Display & 0RB1T Orbital Workstation.
Verifies DT overlay compilation & upstream glymur-cob.dtsi QMP PHY rail polarity
fix, DPU Layer Mixer / HBR3 bandwidth calculations, xrandr safety guards (never
black-screens internal OLED when 0 externals are attached), 0RB1T workstation
launch plans, telemetry bridge mock mode, and Yocto/kas contracts.
"""
from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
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
HOST_OW = ROOT / "host/orbit-workstation"


def load_module(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


DT_CHECK = load_module(SCRIPTS / "check-triple-display-dt.py", "check_triple_display_dt")
DISPLAY = load_module(HOST_OW / "sgl-triple-display", "sgl_triple_display")
WORKSTATION = load_module(HOST_OW / "sgl-orbit-workstation", "sgl_orbit_workstation")
BRIDGE = load_module(HOST_OW / "sgl-0rb1t-bridge.py", "sgl_0rb1t_bridge")

MOCK_XRANDR_3EXT = """\
Screen 0: minimum 320 x 200, current 2944 x 1840, maximum 16384 x 16384
eDP-1 connected primary 2944x1840+0+0 (normal left inverted right x axis y axis) 310mm x 194mm
   2944x1840     90.00*+  60.00
DP-1 connected (normal left inverted right x axis y axis)
   2560x1440     59.95 +
DP-2 connected (normal left inverted right x axis y axis)
   2560x1440     59.95 +
DP-3 connected (normal left inverted right x axis y axis)
   2560x1440     59.95 +
"""

MOCK_XRANDR_0EXT = """\
Screen 0: minimum 320 x 200, current 2944 x 1840, maximum 16384 x 16384
eDP-1 connected primary 2944x1840+0+0
   2944x1840     90.00*+
DP-1 disconnected
DP-2 disconnected
DP-3 disconnected
"""

MOCK_XRANDR_2EXT = """\
Screen 0: minimum 320 x 200, current 2944 x 1840, maximum 16384 x 16384
eDP-1 connected primary 2944x1840+0+0
   2944x1840     90.00*+
DP-1 connected
   2560x1440     60.00 +
DP-2 connected
   2560x1440     60.00 +
DP-3 disconnected
"""


class OrbitDisplayConfigTests(unittest.TestCase):
    def test_kernel_symbols_and_cfg_match(self):
        bare = [
            s.strip() for s in (ROOT / "kernel/triple-display-orbit.txt").read_text().splitlines()
            if s.strip() and not s.strip().startswith("#")
        ]
        cfg = []
        for ln in (ROOT / "meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-triple-display-orbit.cfg").read_text().splitlines():
            s = ln.strip()
            if s.startswith("CONFIG_") and s.endswith("=y"):
                cfg.append(s[len("CONFIG_"):-2])
        self.assertEqual(bare, cfg)
        for req in ("DRM_MSM", "DRM_MSM_DP", "TYPEC_DP_ALTMODE", "UCSI_PMIC_GLINK", "DRM_AUX_HPD_BRIDGE", "DRM_UDL"):
            self.assertIn(req, bare)

    def test_kas_and_recipe(self):
        kas = yaml.safe_load((ROOT / "kas/yoga-83qr-orbit-workstation.yml").read_text())
        self.assertEqual(kas["header"]["version"], 14)
        self.assertIn("sgl-orbit-workstation", kas["local_conf_header"]["yoga_orbit_workstation"])
        bb = (ROOT / "meta-sgl-lenovo-glymur/recipes-core/sgl-orbit-workstation/sgl-orbit-workstation_1.0.bb").read_text()
        self.assertIn('COMPATIBLE_MACHINE = "^yoga-83qr$"', bb)

    def test_reference_dts_sha_preserved(self):
        sha = hashlib.sha256((ROOT / "hardware/glymur-lenovo-yoga-slim7x.dts").read_bytes()).hexdigest()
        self.assertEqual(sha, "daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c")


class TripleDisplayBudgetAndLayoutTests(unittest.TestCase):
    def test_3x1440p_fits_both_2cable_mst_and_3cable_sst(self):
        b_mst = DISPLAY.compute_display_budget([
            {"label": "l", "port": "dock", "width": 2560, "height": 1440, "hz": 60},
            {"label": "c", "port": "dock", "width": 2560, "height": 1440, "hz": 60},
            {"label": "r", "port": "dp1", "width": 2560, "height": 1440, "hz": 60},
        ], include_internal_oled=False, dock_uses_usb3=True)
        self.assertTrue(b_mst["ok"], b_mst)
        self.assertEqual(b_mst["total_layer_mixers"], 3)

        b_sst = DISPLAY.compute_display_budget([
            {"label": "l", "port": "dp0", "width": 2560, "height": 1440, "hz": 60},
            {"label": "c", "port": "dp1", "width": 2560, "height": 1440, "hz": 60},
            {"label": "r", "port": "dp2", "width": 2560, "height": 1440, "hz": 60},
        ], include_internal_oled=True, dock_uses_usb3=False)
        self.assertTrue(b_sst["ok"], b_sst)
        self.assertEqual(b_sst["total_layer_mixers"], 5)

    def test_3x4k60_plus_oled_warns_about_layer_mixers(self):
        b = DISPLAY.compute_display_budget([
            {"label": "l", "port": "dp0", "width": 3840, "height": 2160, "hz": 60},
            {"label": "c", "port": "dp1", "width": 3840, "height": 2160, "hz": 60},
            {"label": "r", "port": "dp2", "width": 3840, "height": 2160, "hz": 60},
        ], include_internal_oled=True, dock_uses_usb3=False)
        self.assertFalse(b["ok"])
        self.assertEqual(b["total_layer_mixers"], 8)
        self.assertTrue(any("Layer Mixers" in w for w in b["warnings"]))

    def test_clamshell_refuses_to_blank_internal_oled_with_zero_externals(self):
        outs = DISPLAY.parse_xrandr_query(MOCK_XRANDR_0EXT)
        plan = DISPLAY.build_xrandr_plan(outs, "clamshell-3x", lid_closed=True)
        self.assertEqual(plan["profile"], "mobile")
        self.assertTrue(plan["internal_enabled"])
        self.assertIn("--primary", plan["command"])
        self.assertTrue(any("falling back safely" in w for w in plan["warnings"]))

    def test_3_externals_clamshell_assigns_left_center_right(self):
        outs = DISPLAY.parse_xrandr_query(MOCK_XRANDR_3EXT)
        plan = DISPLAY.build_xrandr_plan(outs, "clamshell-3x", lid_closed=False)
        self.assertEqual(plan["roles"], {"left": "DP-1", "center": "DP-2", "right": "DP-3", "internal": None})
        self.assertFalse(plan["internal_enabled"])
        self.assertIn("--pos", plan["command"])
        self.assertIn("2560x0", plan["command"])
        self.assertIn("5120x0", plan["command"])

    def test_2cable_mst_warns_when_only_2_externals_appear(self):
        outs = DISPLAY.parse_xrandr_query(MOCK_XRANDR_2EXT)
        plan = DISPLAY.build_xrandr_plan(outs, "dock-2cable-mst", lid_closed=False)
        self.assertTrue(any("DP MST" in w for w in plan["warnings"]))


class RealTripleDisplayDtAuditTests(unittest.TestCase):
    def test_dt_overlay_fixes_v74_qmp_rail_swap_and_passes_audit(self):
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
            (t / "base.dts").write_text(adapted)
            cpp = shutil.which("cpp-13") or shutil.which("cpp") or shutil.which("gcc")
            assert cpp is not None
            cpp_cmd = [cpp] + (["-E"] if Path(cpp).name.startswith("gcc") else []) + [
                "-nostdinc", "-I", str(qcom), "-I", str(inc), "-undef", "-D__DTS__",
                "-x", "assembler-with-cpp", str(t / "base.dts"), "-o", str(t / "base.pp"),
            ]
            subprocess.run(cpp_cmd, check=True, stderr=subprocess.DEVNULL)
            subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-b", "0", "-@", "-i", str(qcom), "-o", str(t / "base.dtb"), str(t / "base.pp")], check=True, stderr=subprocess.DEVNULL)

            # Confirm unmodified v7.4 base FAILS triple-display audit (swapped rails + disabled smb2370_l_e2!)
            pre = DT_CHECK.audit_triple_display_dtb((t / "base.dtb").read_bytes())
            self.assertFalse(pre["ok"])
            self.assertTrue(any("swapped rail bug" in e for e in pre["errors"]))

            # Compile and apply yoga-83qr-triple-display.dtso
            ov = OVERLAYS / "yoga-83qr-triple-display.dtso"
            cpp_ov = [cpp] + (["-E"] if Path(cpp).name.startswith("gcc") else []) + [
                "-nostdinc", "-I", str(qcom), "-I", str(inc), "-undef", "-D__DTS__",
                "-x", "assembler-with-cpp", str(ov), "-o", str(t / "ov.pp"),
            ]
            subprocess.run(cpp_ov, check=True, stderr=subprocess.DEVNULL)
            subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-@", "-o", str(t / "ov.dtbo"), str(t / "ov.pp")], check=True, stderr=subprocess.DEVNULL)
            subprocess.run(["fdtoverlay", "-i", str(t / "base.dtb"), "-o", str(t / "merged.dtb"), str(t / "ov.dtbo")], check=True)

            post = DT_CHECK.audit_triple_display_dtb((t / "merged.dtb").read_bytes())
            self.assertTrue(post["ok"], post)
            self.assertTrue(post["smb2370_l_e2_okay"])
            for tag in ("dp0", "dp1", "dp2"):
                self.assertTrue(post["ports"][tag]["mst_dual_pixel_clocks"])
                self.assertTrue(post["ports"][tag]["endpoint_symmetric"])
                self.assertEqual(post["ports"][tag]["max_link_hz"], 8100000000)


class OrbitWorkstationAndBridgeTests(unittest.TestCase):
    def test_workstation_3screen_plan_and_mock_bridge(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            orbit = t / "0RB1T"
            slab = t / "sgl-space-lab"
            orbit.mkdir()
            slab.mkdir()
            (orbit / "0rb1t").write_bytes(b"#!/bin/sh\n")
            (orbit / "0rb1t-desk").write_bytes(b"#!/bin/sh\n")
            (slab / "space-lab").write_bytes(b"#!/bin/sh\n")

            plan = WORKSTATION.build_workstation_plan("3-screen", orbit_dir=orbit, spacelab_dir=slab, orbit_port=8080)
            self.assertEqual(len(plan["services"]), 1)
            self.assertEqual(plan["services"][0]["name"], "0rb1t-host")
            self.assertEqual([w["role"] for w in plan["windows"]], ["center", "left", "right"])
            self.assertEqual(plan["sgl_quadrants_top_reserve_px"], 40)

        cli = subprocess.run(
            ["python3", str(HOST_OW / "sgl-0rb1t-bridge.py"), "--mode", "mock", "--once"],
            capture_output=True, text=True, check=True,
        )
        self.assertIn("0RB1T ORBITAL RESEARCH WORKSTATION", cli.stdout)
        self.assertIn("card0-DP-1, card0-DP-2, card0-DP-3", cli.stdout)


if __name__ == "__main__":
    unittest.main()
