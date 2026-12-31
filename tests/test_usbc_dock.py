"""Tests for USB-C UCSI, DisplayPort Alt-Mode overlay, patch, and dock host helpers."""

import os
from pathlib import Path
import py_compile
import re
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS_ROOT = Path.home() / "sgl-swarm" / "tools" / "root"
UPSTREAM_REF = Path.home() / "sgl-swarm" / "upstream-ref"

CHECK_USBC_GRAPH = ROOT / "scripts" / "check-usbc-graph.py"
AUDIT_V12 = ROOT / "scripts" / "audit-v12.py"
MAHUA_PY = ROOT / "scripts" / "mahua.py"
HW_KERNEL = ROOT / "scripts" / "hw-kernel.py"
BASE_DTS = ROOT / "hardware" / "glymur-lenovo-yoga-slim7x.dts"
OVERLAY_DTSO = ROOT / "hardware" / "overlays" / "yoga-83qr-usbc-dp-altmode.dtso"
PATCH_DIR = ROOT / "kernel" / "patches"
PATCH_0004 = PATCH_DIR / "0004-ucsi-glink-glymur-quirks.patch"
USBC_DOCK_CFG = ROOT / "kernel" / "usbc-dock.txt"
YOCTO_DOCK_CFG = (
    ROOT / "meta-sgl-lenovo-glymur" / "recipes-kernel" / "linux" / "files"
    / "yoga-83qr-usbc-dock.cfg"
)
KAS_DOCK = ROOT / "kas" / "yoga-83qr-dock.yml"
HOST_DOCK_DIR = ROOT / "host" / "dock"
DOC_USBC_DOCK = ROOT / "docs" / "USBC-DOCK.md"

GRAPH = runpy.run_path(str(CHECK_USBC_GRAPH))
AUDIT = runpy.run_path(str(AUDIT_V12))
MAHUA = runpy.run_path(str(MAHUA_PY))


def _be32(val: int) -> bytes:
    return struct.pack(">I", val)


def _valid_mahua_props() -> dict[str, dict[str, bytes]]:
    """Build a minimal synthetic FDT property map passing check-usbc-graph.py."""
    props: dict[str, dict[str, bytes]] = {
        "/": {"compatible": b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0"},
        "/pmic-glink": {"status": b"okay\0"},
    }
    ph = 1
    for idx, usb_path, phy_path, _, _ in GRAPH["PORTS"]:
        conn = f"/pmic-glink/connector@{idx}"
        props[conn] = {"compatible": b"usb-c-connector\0"}
        props[usb_path] = {"status": b"okay\0"}
        props[phy_path] = {"status": b"okay\0"}

        hs_a, hs_b = ph, ph + 1
        ss_a, ss_b = ph + 2, ph + 3
        ph += 4

        props[f"{conn}/ports/port@0/endpoint"] = {
            "phandle": _be32(hs_a),
            "remote-endpoint": _be32(hs_b),
        }
        props[f"{usb_path}/ports/port@0/endpoint"] = {
            "phandle": _be32(hs_b),
            "remote-endpoint": _be32(hs_a),
        }
        props[f"{conn}/ports/port@1/endpoint"] = {
            "phandle": _be32(ss_a),
            "remote-endpoint": _be32(ss_b),
        }
        props[f"{phy_path}/ports/port@0/endpoint"] = {
            "phandle": _be32(ss_b),
            "remote-endpoint": _be32(ss_a),
        }

    for _, pmic_path in GRAPH["SMB2370_PMICS"]:
        props[pmic_path] = {"status": b"okay\0"}
        props[f"{pmic_path}/phy@fd00"] = {"status": b"okay\0"}

    return props


def _dtc_toolchain_env() -> dict[str, str] | None:
    """Return environment with cpp-13, dtc, and fdtoverlay, or None if unavailable."""
    env = os.environ.copy()
    tools_bin = TOOLS_ROOT / "usr" / "bin"
    if tools_bin.is_dir():
        env["PATH"] = f"{tools_bin}:{TOOLS_ROOT / 'bin'}:{env.get('PATH', '')}"
        lib_a = TOOLS_ROOT / "usr" / "lib" / "x86_64-linux-gnu"
        lib_b = TOOLS_ROOT / "usr" / "lib"
        ld = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = f"{lib_a}:{lib_b}:{ld}" if ld else f"{lib_a}:{lib_b}"

    needed = ("cpp-13", "dtc", "fdtoverlay")
    if not all(shutil.which(cmd, path=env.get("PATH")) for cmd in needed):
        return None
    if not (UPSTREAM_REF / "v7.4" / "arch" / "arm64" / "boot" / "dts" / "qcom").is_dir():
        return None
    return env


def _compile_dts(dts: Path, out: Path, inc_dir: Path, env: dict[str, str], overlay: bool) -> None:
    qcom = UPSTREAM_REF / "v7.4" / "arch" / "arm64" / "boot" / "dts" / "qcom"
    inc = UPSTREAM_REF / "v7.4" / "include"
    pp = out.with_suffix(".pp")
    subprocess.run(
        [
            "cpp-13", "-nostdinc",
            "-I", str(inc_dir),
            "-I", str(qcom),
            "-I", str(inc),
            "-undef", "-D__DTS__", "-x", "assembler-with-cpp",
            str(dts), "-o", str(pp),
        ],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    cmd = ["dtc", "-I", "dts", "-O", "dtb", "-@", "-i", str(qcom), "-i", str(inc_dir)]
    if not overlay:
        cmd += ["-b", "0"]
    cmd += ["-o", str(out), str(pp)]
    subprocess.run(cmd, env=env, check=True, capture_output=True, text=True)


class CheckUsbcGraphTests(unittest.TestCase):
    def test_is_enabled(self):
        is_enabled = GRAPH["is_enabled"]
        self.assertTrue(is_enabled({}))
        self.assertTrue(is_enabled({"status": b"okay\0"}))
        self.assertTrue(is_enabled({"status": b"ok\0"}))
        self.assertFalse(is_enabled({"status": b"disabled\0"}))

    def test_verify_accepts_valid_graph(self):
        GRAPH["verify"](_valid_mahua_props())

    def test_verify_rejects_broken_graphs(self):
        verify = GRAPH["verify"]

        def mutate(fn):
            props = _valid_mahua_props()
            fn(props)
            return props

        bad_cases = {
            "wrong_compatible": mutate(
                lambda p: p["/"].__setitem__("compatible", b"other,board\0")
            ),
            "pmic_glink_disabled": mutate(
                lambda p: p["/pmic-glink"].__setitem__("status", b"disabled\0")
            ),
            "smb2370_l_e2_disabled": mutate(
                lambda p: p["/soc@0/arbiter@c400000/spmi@c448000/pmic@b"].__setitem__(
                    "status", b"disabled\0"
                )
            ),
            "smb2370_l_e2_repeater_disabled": mutate(
                lambda p: p["/soc@0/arbiter@c400000/spmi@c448000/pmic@b/phy@fd00"].__setitem__(
                    "status", b"disabled\0"
                )
            ),
            "asymmetric_remote_endpoint": mutate(
                lambda p: p["/pmic-glink/connector@0/ports/port@1/endpoint"].__setitem__(
                    "remote-endpoint", _be32(9999)
                )
            ),
            "duplicate_phandle": mutate(
                lambda p: p["/soc@0/phy@fd5000/ports/port@0/endpoint"].__setitem__(
                    "phandle",
                    p["/pmic-glink/connector@0/ports/port@1/endpoint"]["phandle"],
                )
            ),
            "usb2_disabled": mutate(
                lambda p: p["/soc@0/usb@a000000"].__setitem__("status", b"disabled\0")
            ),
        }
        for name, props in bad_cases.items():
            with self.subTest(case=name), self.assertRaises(ValueError):
                verify(props)


class OverlayAndDtbTests(unittest.TestCase):
    def test_overlay_source_conventions(self):
        raw = OVERLAY_DTSO.read_bytes()
        self.assertNotIn(b"\r\n", raw, "Overlay must use Unix LF line endings")
        text = raw.decode("utf-8")
        # Strip C/C++ comments before checking directives
        stripped = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        stripped = re.sub(r"//.*", "", stripped).lstrip()
        self.assertTrue(stripped.startswith("/dts-v1/;"), "Overlay must start with /dts-v1/;")
        self.assertIn("/plugin/;", stripped[:64], "Overlay must declare /plugin/;")

        for label in (
            "&smb2370_l_e2",
            "&usb_0", "&usb_1", "&usb_2",
            "&usb_0_qmpphy", "&usb_1_qmpphy", "&usb_2_qmpphy",
            "&usb_dp_qmpphy_dp_in", "&usb_1_qmpphy_dp_in", "&usb_2_qmpphy_dp_in",
            "&mdss_dp0", "&mdss_dp1", "&mdss_dp2",
            "&mdss_dp0_out", "&mdss_dp1_out", "&mdss_dp2_out",
        ):
            self.assertIn(label, text, f"Missing expected target {label}")

    def test_dtc_fdtoverlay_and_graph_verification(self):
        env = _dtc_toolchain_env()
        if env is None:
            self.skipTest("Requires cpp-13, dtc, fdtoverlay, and upstream-ref/v7.4")

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            base_dts = tmp / "mahua-base.dts"
            base_dts.write_text(MAHUA["adapt"](BASE_DTS.read_text()))
            base_dtb = tmp / "base.dtb"
            ov_dtbo = tmp / "overlay.dtbo"
            merged_dtb = tmp / "merged.dtb"

            _compile_dts(base_dts, base_dtb, BASE_DTS.parent, env, overlay=False)
            _compile_dts(OVERLAY_DTSO, ov_dtbo, OVERLAY_DTSO.parent, env, overlay=True)

            # Base v7.4 board DTS leaves smb2370_l_e2 disabled, so check-usbc-graph.py must fail.
            base_res = subprocess.run(
                [sys.executable, str(CHECK_USBC_GRAPH), str(base_dtb)],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(base_res.returncode, 0)
            self.assertIn("smb2370_l_e2", base_res.stderr)

            subprocess.run(
                ["fdtoverlay", "-i", str(base_dtb), "-o", str(merged_dtb), str(ov_dtbo)],
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )

            merged_res = subprocess.run(
                [sys.executable, str(CHECK_USBC_GRAPH), str(merged_dtb)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(merged_res.returncode, 0, merged_res.stderr)
            self.assertIn("Mahua USB-C graph verified", merged_res.stdout)

            props = AUDIT["nodes"](merged_dtb.read_bytes())
            AUDIT["audit"](props)

            # Verify SMB2370 pmic@b enabled and USB/PHY properties & DP Alt-Mode wiring
            self.assertEqual(
                props["/soc@0/arbiter@c400000/spmi@c448000/pmic@b"]["status"],
                b"okay\0",
            )
            for usb_path in ("/soc@0/usb@a600000", "/soc@0/usb@a800000", "/soc@0/usb@a000000"):
                self.assertIn("snps,resume-hs-terminations", props[usb_path])
                self.assertEqual(props[usb_path].get("dr_mode"), b"host\0")

            # Match exact regulator phandles by regulator-name for robustness
            reg_by_name = {
                node["regulator-name"].rstrip(b"\0").decode("ascii"): node["phandle"]
                for node in props.values()
                if "regulator-name" in node and "phandle" in node
            }
            expected_rails = (
                ("/soc@0/phy@fd5000", "/soc@0/display-subsystem@ae00000/displayport-controller@af54000",
                 "vreg_l3f_e0", "vreg_l4h_e0", "vreg_l2f_e0"),
                ("/soc@0/phy@fde000", "/soc@0/display-subsystem@ae00000/displayport-controller@af5c000",
                 "vreg_l1h_e0", "vreg_l4h_e0", "vreg_l2f_e0"),
                ("/soc@0/phy@88e1000", "/soc@0/display-subsystem@ae00000/displayport-controller@af64000",
                 "vreg_l4c_e1", "vreg_l4f_e1", "vreg_l4f_e1"),
            )
            for phy_path, dp_path, r_phy, r_pll, r_ref in expected_rails:
                phy_node = props[phy_path]
                self.assertIn("mode-switch", phy_node)
                self.assertIn("orientation-switch", phy_node)
                self.assertEqual(phy_node["vdda-phy-supply"], reg_by_name[r_phy])
                self.assertEqual(phy_node["vdda-pll-supply"], reg_by_name[r_pll])
                self.assertEqual(phy_node["refgen-supply"], reg_by_name[r_ref])

                self.assertEqual(props[dp_path]["status"], b"okay\0")
                dp_out = f"{dp_path}/ports/port@1/endpoint"
                phy_dp_in = f"{phy_path}/ports/port@2/endpoint"
                GRAPH["check_symmetric"](props, dp_out, phy_dp_in, dp_out, phy_dp_in)
                self.assertIn("link-frequencies", props[dp_out])

            # Ensure critical thermal trips stay <= 115000 mC
            for path, node in props.items():
                if "/thermal-zones/" in path and node.get("type") == b"critical\0":
                    temp_mc, = struct.unpack(">I", node["temperature"])
                    self.assertLessEqual(temp_mc, 115000, f"Thermal trip too high at {path}")


class PatchAndKernelConfigTests(unittest.TestCase):
    HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

    def _validate_unified_diff(self, path: Path) -> None:
        raw = path.read_bytes()
        self.assertNotIn(b"\r\n", raw, f"{path.name} must use Unix LF line endings")
        lines = raw.decode("utf-8").splitlines()
        self.assertTrue(any(line.startswith("--- ") for line in lines), f"{path.name}: missing ---")
        self.assertTrue(any(line.startswith("+++ ") for line in lines), f"{path.name}: missing +++")

        hunk_count = 0
        i = 0
        while i < len(lines):
            m = self.HUNK_RE.match(lines[i])
            if not m:
                i += 1
                continue
            hunk_count += 1
            expected_old = int(m.group(2) if m.group(2) is not None else 1)
            expected_new = int(m.group(4) if m.group(4) is not None else 1)
            seen_old = 0
            seen_new = 0
            i += 1
            while i < len(lines) and (seen_old < expected_old or seen_new < expected_new):
                line = lines[i]
                if line.startswith("\\ No newline at end of file"):
                    i += 1
                    continue
                if line.startswith(" "):
                    seen_old += 1
                    seen_new += 1
                elif line.startswith("-"):
                    seen_old += 1
                elif line.startswith("+"):
                    seen_new += 1
                else:
                    self.fail(f"{path.name}: unexpected hunk line {line!r}")
                i += 1
            self.assertEqual(seen_old, expected_old, f"{path.name}: old count mismatch in hunk {hunk_count}")
            self.assertEqual(seen_new, expected_new, f"{path.name}: new count mismatch in hunk {hunk_count}")
        self.assertGreater(hunk_count, 0, f"{path.name}: no unified diff hunks found")

    def test_all_patches_have_valid_unified_diff_structure(self):
        patches = sorted(PATCH_DIR.glob("*.patch"))
        self.assertIn(PATCH_0004, patches)
        for patch_file in patches:
            with self.subTest(patch=patch_file.name):
                self._validate_unified_diff(patch_file)

        text = PATCH_0004.read_text()
        self.assertIn("drivers/usb/typec/ucsi/ucsi_glink.c", text)
        self.assertIn("quirk_glymur", text)
        self.assertIn("UCSI_DELAY_DEVICE_PDOS | UCSI_USB4_IMPLIES_USB", text)
        self.assertIn("PMIC_GLINK_UCSI_INIT_RETRIES", text)
        self.assertIn("ret = ucsi_register(ucsi->ucsi);", text)

    def test_patch_0004_applies_cleanly_to_upstream_ref(self):
        src = UPSTREAM_REF / "master" / "drivers" / "usb" / "typec" / "ucsi" / "ucsi_glink.c"
        if not src.is_file() or not shutil.which("patch"):
            self.skipTest("Requires patch tool and upstream-ref/master ucsi_glink.c")

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            dst = tmp / "drivers" / "usb" / "typec" / "ucsi" / "ucsi_glink.c"
            dst.parent.mkdir(parents=True)
            shutil.copy2(src, dst)
            res = subprocess.run(
                ["patch", "--dry-run", "-p1", "--fuzz=0", "-d", str(tmp), "-i", str(PATCH_0004)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_usbc_dock_kconfig_fragment(self):
        raw = USBC_DOCK_CFG.read_bytes()
        self.assertNotIn(b"\r\n", raw)
        symbols = {
            line.strip()
            for line in raw.decode("utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }
        for required in (
            "USB_ROLE_SWITCH",
            "TYPEC_UCSI",
            "UCSI_PMIC_GLINK",
            "TYPEC_DP_ALTMODE",
            "PHY_QCOM_EUSB2_REPEATER",
            "DRM_MSM_DP",
            "USB_RTL8152",
            "SND_USB_AUDIO",
        ):
            self.assertIn(required, symbols)
        for forbidden in ("MODULES", "USB_GADGET", "USB_DWC3_DUAL_ROLE", "USB_DWC3_GADGET", "USB4", "PCI"):
            self.assertNotIn(forbidden, symbols)

        # Verify scripts/hw-kernel.py wires all symbols from kernel/usbc-dock.txt
        hwk = runpy.run_path(str(HW_KERNEL))
        self.assertTrue(symbols.issubset(set(hwk["ADD"])))
        for disabled in ("MODULES", "USB_GADGET", "USB_DWC3_DUAL_ROLE", "USB_DWC3_GADGET", "USB4"):
            self.assertIn(disabled, hwk["OFF"])

        # Verify the external .cfg fragment stays 1-to-1 with kernel/usbc-dock.txt
        cfg_lines = YOCTO_DOCK_CFG.read_text().splitlines()
        cfg_enabled = {
            line[len("CONFIG_"):-len("=y")]
            for line in cfg_lines
            if line.startswith("CONFIG_") and line.endswith("=y")
        }
        self.assertEqual(cfg_enabled, symbols)
        for disabled in ("MODULES", "USB_DWC3_DUAL_ROLE", "USB_DWC3_GADGET", "USB_GADGET", "USB4"):
            self.assertIn(f"# CONFIG_{disabled} is not set", cfg_lines)

    def test_kas_dock_overlay_profile(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("Requires PyYAML")

        doc = yaml.safe_load(KAS_DOCK.read_text())
        self.assertIn("kas/yoga-83qr-wifi.yml", doc["header"]["includes"])
        self.assertEqual(doc["target"], ["sgl-yoga-wifi"])
        hdr = doc["local_conf_header"]["yoga_dock"]
        self.assertIn('DISTRO_FEATURES:append = " alsa"', hdr)
        for pkg in ("xrandr", "usbutils", "alsa-utils", "ethtool"):
            self.assertIn(pkg, hdr)


class HostScriptsAndDocsTests(unittest.TestCase):
    def test_line_endings_and_syntax(self):
        files = [
            CHECK_USBC_GRAPH,
            HW_KERNEL,
            Path(__file__),
            OVERLAY_DTSO,
            PATCH_0004,
            USBC_DOCK_CFG,
            YOCTO_DOCK_CFG,
            KAS_DOCK,
            DOC_USBC_DOCK,
            HOST_DOCK_DIR / "90-sgl-dock.rules",
            HOST_DOCK_DIR / "sgl-dock-display.service",
            HOST_DOCK_DIR / "README.md",
            HOST_DOCK_DIR / "sgl-dock-display",
            HOST_DOCK_DIR / "sgl-usbc-diag",
        ]
        for path in files:
            self.assertTrue(path.is_file(), f"Missing {path}")
            self.assertNotIn(b"\r\n", path.read_bytes(), f"CRLF detected in {path}")

        py_compile.compile(str(CHECK_USBC_GRAPH), doraise=True)
        py_compile.compile(str(HW_KERNEL), doraise=True)
        py_compile.compile(str(__file__), doraise=True)

        rules = (HOST_DOCK_DIR / "90-sgl-dock.rules").read_text()
        self.assertIn('SUBSYSTEM=="drm"', rules)
        self.assertIn('ENV{DEVTYPE}=="typec_partner"', rules)
        self.assertIn("systemctl --no-block start sgl-dock-display.service", rules)
        self.assertNotIn("/usr/local/bin/sgl-dock-display", rules)

        svc = (HOST_DOCK_DIR / "sgl-dock-display.service").read_text()
        self.assertIn("Type=oneshot", svc)
        self.assertIn("ExecStart=/usr/local/bin/sgl-dock-display --udev", svc)

        if os.name == "posix":
            for script in (HOST_DOCK_DIR / "sgl-dock-display", HOST_DOCK_DIR / "sgl-usbc-diag"):
                for shell in ("sh", "bash"):
                    if shutil.which(shell):
                        res = subprocess.run([shell, "-n", str(script)], capture_output=True, text=True)
                        self.assertEqual(res.returncode, 0, f"{script.name} {shell} -n failed: {res.stderr}")

    @unittest.skipUnless(os.name == "posix", "Requires POSIX shell")
    def test_sgl_dock_display_mock_xrandr(self):
        script = HOST_DOCK_DIR / "sgl-dock-display"
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            log_file = tmp / "xrandr.log"
            query_file = tmp / "query.txt"
            mock_xrandr = tmp / "mock-xrandr"
            mock_xrandr.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = \"--query\" ]; then\n"
                f"  if [ -f \"{tmp / 'no-display'}\" ]; then exit 1; fi\n"
                f"  cat \"{query_file}\"\n"
                "  exit 0\n"
                "fi\n"
                f"printf '%s\\n' \"$*\" >> \"{log_file}\"\n"
            )
            mock_xrandr.chmod(0o755)

            env = os.environ.copy()
            env.update({
                "SGL_DOCK_XRANDR": str(mock_xrandr),
                "SGL_DOCK_DISPLAY": ":0",
                "SGL_DOCK_XAUTHORITY": str(tmp / "xauth"),
                "SGL_DOCK_LOCK": str(tmp / "dock.lock"),
                "SGL_DOCK_NO_SYSLOG": "1",
            })

            query_file.write_text(
                "Screen 0: minimum 320 x 200, current 2944 x 1840, maximum 16384 x 16384\n"
                "eDP-1 connected primary 2944x1840+0+0 (normal left inverted right) 310mm x 194mm\n"
                "   2944x1840     60.00*+\n"
                "DP-1-1 connected (normal left inverted right)\n"
                "   1920x1080     60.00 +\n"
            )
            status = subprocess.run([str(script), "status"], env=env, check=True, capture_output=True, text=True)
            self.assertIn("internal=eDP-1", status.stdout)
            self.assertIn("output=DP-1-1 role=external state=connected", status.stdout)

            subprocess.run([str(script), "extend"], env=env, check=True, capture_output=True, text=True)
            self.assertEqual(
                log_file.read_text().strip(),
                "--output eDP-1 --auto --primary --output DP-1-1 --auto --right-of eDP-1",
            )

            # Simulate unplugging DP-1-1 while it was still active: eDP-1 must be rescued.
            log_file.unlink()
            query_file.write_text(
                "Screen 0: minimum 320 x 200, current 1920 x 1080, maximum 16384 x 16384\n"
                "eDP-1 connected (normal left inverted right)\n"
                "   2944x1840     60.00 +\n"
                "DP-1-1 disconnected primary 1920x1080+0+0 (normal left inverted right)\n"
            )
            subprocess.run([str(script), "apply"], env=env, check=True, capture_output=True, text=True)
            self.assertEqual(
                log_file.read_text().strip(),
                "--output eDP-1 --auto --primary --output DP-1-1 --off",
            )

            # In --udev mode, missing X display must exit cleanly (0).
            (tmp / "no-display").write_text("1\n")
            udev_res = subprocess.run([str(script), "--udev", "apply"], env=env, capture_output=True, text=True)
            self.assertEqual(udev_res.returncode, 0, udev_res.stderr)
            (tmp / "no-display").unlink()

            # Stale lock PID is reclaimed cleanly.
            lock_dir = Path(env["SGL_DOCK_LOCK"])
            lock_dir.mkdir()
            (lock_dir / "pid").write_text("999999\n")
            log_file.unlink(missing_ok=True)
            stale_res = subprocess.run([str(script), "--udev", "apply"], env=env, capture_output=True, text=True)
            self.assertEqual(stale_res.returncode, 0, stale_res.stderr)
            self.assertFalse(lock_dir.exists())

            # Live PID contention skips duplicate --udev run cleanly without invoking xrandr.
            lock_dir.mkdir()
            (lock_dir / "pid").write_text(f"{os.getpid()}\n")
            log_file.unlink(missing_ok=True)
            busy_res = subprocess.run(
                [str(script), "--udev", "apply"], env=env, capture_output=True, text=True
            )
            self.assertEqual(busy_res.returncode, 0, busy_res.stderr)
            self.assertFalse(log_file.exists(), "xrandr must not run while lock is held")
            shutil.rmtree(lock_dir, ignore_errors=True)

            # Default unified lock path works cleanly without SGL_DOCK_LOCK.
            default_lock_env = {k: v for k, v in env.items() if k != "SGL_DOCK_LOCK"}
            default_lock_env["SGL_DOCK_USER"] = os.environ.get("USER", "yoga")
            default_res = subprocess.run(
                [str(script), "--udev", "apply"], env=default_lock_env, capture_output=True, text=True
            )
            self.assertEqual(default_res.returncode, 0, default_res.stderr)

    @unittest.skipUnless(os.name == "posix", "Requires POSIX shell")
    def test_sgl_usbc_diag_mock_sysfs(self):
        script = HOST_DOCK_DIR / "sgl-usbc-diag"
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            sys_root = tmp / "sys"
            proc_root = tmp / "proc"
            dmesg_file = tmp / "dmesg.log"

            # Healthy mock tree
            (sys_root / "class" / "remoteproc" / "remoteproc0").mkdir(parents=True)
            (sys_root / "class" / "remoteproc" / "remoteproc0" / "name").write_text("soccp\n")
            (sys_root / "class" / "remoteproc" / "remoteproc0" / "state").write_text("running\n")

            drv_dir = sys_root / "drivers" / "pmic_glink"
            drv_dir.mkdir(parents=True)
            glink_dev = sys_root / "bus" / "platform" / "devices" / "pmic-glink"
            glink_dev.mkdir(parents=True)
            (glink_dev / "driver").symlink_to(drv_dir)

            for idx in range(3):
                pdir = sys_root / "class" / "typec" / f"port{idx}"
                pdir.mkdir(parents=True)
                (pdir / "data_role").write_text("[host] device\n")
                (pdir / "power_role").write_text("[source] sink\n")
                (pdir / "power_operation_mode").write_text("usb_power_delivery\n")
                (pdir / "orientation").write_text("normal\n")
                (pdir / "usb_power_delivery_revision").write_text("3.0\n")

            (sys_root / "class" / "usb_role" / "usb_0-role-switch").mkdir(parents=True)
            (sys_root / "class" / "usb_role" / "usb_0-role-switch" / "role").write_text("host\n")

            edp = sys_root / "class" / "drm" / "card0-eDP-1"
            edp.mkdir(parents=True)
            (edp / "status").write_text("connected\n")
            (edp / "enabled").write_text("enabled\n")
            (edp / "dpms").write_text("On\n")
            (edp / "modes").write_text("2944x1840\n")

            r8152_drv = sys_root / "drivers" / "r8152"
            r8152_drv.mkdir(parents=True)
            net_dev = sys_root / "class" / "net" / "eth0"
            (net_dev / "device").mkdir(parents=True)
            (net_dev / "device" / "driver").symlink_to(r8152_drv)
            (net_dev / "operstate").write_text("up\n")
            (net_dev / "carrier").write_text("1\n")
            (net_dev / "speed").write_text("1000\n")
            (net_dev / "address").write_text("00:11:22:33:44:55\n")

            (proc_root / "device-tree").mkdir(parents=True)
            (proc_root / "device-tree" / "model").write_text("Lenovo Yoga Slim 7x Gen 11\0")
            (proc_root / "device-tree" / "compatible").write_text("lenovo,yoga-slim7x-gen11\0qcom,mahua\0")
            dmesg_file.write_text("[    4.100000] qcom_pmic_glink_ucsi: UCSI PPM init succeeded on attempt 2/3\n")

            env = os.environ.copy()
            env.update({
                "SGL_DIAG_SYS": str(sys_root),
                "SGL_DIAG_PROC": str(proc_root),
                "SGL_DIAG_DMESG": str(dmesg_file),
            })

            ok_res = subprocess.run([str(script), "--strict"], env=env, capture_output=True, text=True)
            self.assertEqual(ok_res.returncode, 0, ok_res.stdout + ok_res.stderr)
            self.assertIn("FAIL=0", ok_res.stdout)

            # Broken UCSI case: no Type-C ports + PPM init failed in dmesg -> --strict exits 1.
            shutil.rmtree(sys_root / "class" / "typec")
            dmesg_file.write_text("[    4.100000] ucsi_glink: PPM init failed (-110)\n")
            fail_res = subprocess.run([str(script), "--strict"], env=env, capture_output=True, text=True)
            self.assertEqual(fail_res.returncode, 1, fail_res.stdout)
            self.assertIn("[FAIL]", fail_res.stdout)


if __name__ == "__main__":
    unittest.main()
