"""Tests for upstream Linux 7.5 Mahua/Yoga DT sync, EC patch, config, and host EC tool."""
import hashlib
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import struct
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
REF_DTS = ROOT / "hardware/glymur-lenovo-yoga-slim7x.dts"
REF_SHA = "daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c"

STANDALONE_DTS = ROOT / "hardware/mahua-lenovo-yoga-slim7x-gen11.dts"
OVERLAY_DTSO = ROOT / "hardware/overlays/yoga-83qr-upstream-sync.dtso"
EC_PATCH = ROOT / "kernel/patches/0003-platform-arm64-lenovo-yoga-slim7x-gen11-ec.patch"
UPSTREAM_CFG = ROOT / "kernel/upstream-sync.txt"
EC_KCONFIG_FRAG = ROOT / "meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-ec.cfg"
KAS_YML = ROOT / "kas/yoga-83qr-upstream-dt.yml"
HARDWARE_CFG = ROOT / "kernel/hardware.txt"
DISABLED_CFG = ROOT / "kernel/disabled-symbols.txt"
BUILD_DT_SCRIPT = ROOT / "scripts/build-mahua-upstream-dt.py"
EC_CTL = ROOT / "host/ec/sgl-ec-ctl"
EC_RULES = ROOT / "host/ec/90-sgl-ec.rules"
EC_README = ROOT / "host/ec/README.md"
SYNC_DOC = ROOT / "docs/UPSTREAM-DT-SYNC.md"

OMIT_PMICS = (
    "pmcx0102_d_e0",
    "pmcx0102_d0_thermal",
    "pmh0104_i_e0",
    "pmh0104_i0_thermal",
    "pmh0104_j_e0",
    "pmh0104_j0_thermal",
)

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def strip_dts_comments(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    text = re.sub(r"//[^\n]*", "", text)
    return text


def parse_unified_diff(patch_text):
    """Validate unified diff structure and return per-file hunk counts."""
    files = {}
    current = None
    lines = patch_text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("diff --git "):
            parts = line.split()
            if len(parts) < 4 or not parts[2].startswith("a/") or not parts[3].startswith("b/"):
                raise AssertionError(f"Malformed diff --git header: {line}")
            current = parts[3][2:]
            files[current] = {"old": None, "new": None, "hunks": 0}
            i += 1
            continue
        if line.startswith("--- ") and current is not None:
            files[current]["old"] = line[4:].strip()
            i += 1
            continue
        if line.startswith("+++ ") and current is not None:
            files[current]["new"] = line[4:].strip()
            i += 1
            continue
        m = HUNK_RE.match(line)
        if m:
            if current is None:
                raise AssertionError(f"Hunk without file header: {line}")
            old_expected = int(m.group(2) if m.group(2) is not None else "1")
            new_expected = int(m.group(4) if m.group(4) is not None else "1")
            old_seen = 0
            new_seen = 0
            i += 1
            while i < len(lines) and (old_seen < old_expected or new_seen < new_expected):
                hline = lines[i]
                if hline == r"\ No newline at end of file":
                    i += 1
                    continue
                if not hline:
                    raise AssertionError(f"Unexpected empty line inside hunk for {current}")
                prefix = hline[0]
                if prefix == " ":
                    old_seen += 1
                    new_seen += 1
                elif prefix == "-":
                    old_seen += 1
                elif prefix == "+":
                    new_seen += 1
                else:
                    raise AssertionError(f"Unexpected hunk line prefix {prefix!r} in {current}: {hline}")
                i += 1
            if old_seen != old_expected or new_seen != new_expected:
                raise AssertionError(
                    f"Hunk length mismatch in {current}: "
                    f"expected (-{old_expected}, +{new_expected}), got (-{old_seen}, +{new_seen})"
                )
            files[current]["hunks"] += 1
            continue
        i += 1
    return files


class TestPinnedAndSafetyInvariants(unittest.TestCase):
    def test_pinned_v74_dts_unchanged(self):
        self.assertTrue(REF_DTS.is_file(), f"Missing {REF_DTS}")
        digest = hashlib.sha256(REF_DTS.read_bytes()).hexdigest()
        self.assertEqual(digest, REF_SHA)

    def test_branch_files_exist_with_unix_lf(self):
        branch_files = (
            STANDALONE_DTS,
            OVERLAY_DTSO,
            EC_PATCH,
            UPSTREAM_CFG,
            EC_KCONFIG_FRAG,
            KAS_YML,
            BUILD_DT_SCRIPT,
            EC_CTL,
            EC_RULES,
            EC_README,
            Path(__file__).resolve(),
            SYNC_DOC,
        )
        for path in branch_files:
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertTrue(path.is_file(), f"Missing file: {path}")
                raw = path.read_bytes()
                self.assertNotIn(b"\r\n", raw, f"CRLF line endings in {path}")


class TestMahuaUpstreamDtsAndDtsoStructure(unittest.TestCase):
    def test_standalone_dts_structure(self):
        text = STANDALONE_DTS.read_text(encoding="utf-8")
        stripped = strip_dts_comments(text)
        self.assertTrue(stripped.lstrip().startswith("/dts-v1/;"))

        for inc in (
            '#include "mahua.dtsi"',
            '#include "pmcx0102.dtsi"',
            '#include "pmh0101.dtsi"',
            '#include "pmh0110-glymur.dtsi"',
            '#include "pmh0104-glymur.dtsi"',
            '#include "pmk8850.dtsi"',
            '#include "smb2370.dtsi"',
        ):
            self.assertIn(inc, text)

        for label in OMIT_PMICS:
            self.assertIn(f"/delete-node/ &{label};", text)

        for forbidden in ("glymur-cob.dtsi", "vreg_l15b0", "rpmh_vregs_"):
            self.assertNotIn(forbidden, text)

        for expected in (
            'model = "Lenovo Yoga Slim 7x Gen 11 (83QR X2E-80-100 Mahua)";',
            'compatible = "lenovo,yoga-slim7x-gen11", "qcom,mahua";',
            "compatible = \"lenovo,yoga-slim7x-gen11-ec\";",
            "reg = <0x70>;",
            "interrupts-extended = <&tlmm 66 IRQ_TYPE_EDGE_FALLING>;",
            "pinctrl-0 = <&ec_int_n_default>;",
            'compatible = "qcom,adreno-gmu-x285.0", "qcom,adreno-gmu";',
            'compatible = "qcom,adreno-44060000", "qcom,adreno";',
            "vdd-micb-supply = <&vreg_l1b_e0>;",
            "qcom,dmic-sample-rate = <4800000>;",
            "/delete-property/ #sound-dai-cells;",
            'compatible = "samsung,atna40hq08", "samsung,atna33xc20";',
            "snps,resume-hs-terminations;",
            "<65 1>;",
            "vreg_s9f_e0: smps9",
            "regulator-always-on;",
            "regulator-boot-on;",
            "regulator-min-microvolt = <1216000>;",
            "regulator-min-microvolt = <952000>;",
            "regulator-min-microvolt = <944000>;",
            "regulator-min-microvolt = <904000>;",
        ):
            self.assertIn(expected, text)

        self.assertRegex(
            text,
            r"ec_int_n_default:\s*ec-int-n-state\s*\{[^}]*pins\s*=\s*\"gpio66\";[^}]*bias-pull-up;",
        )
        self.assertRegex(
            text,
            r"&smb2370_l_e2\s*\{[^}]*status\s*=\s*\"okay\";",
        )

    def test_overlay_dtso_structure(self):
        text = OVERLAY_DTSO.read_text(encoding="utf-8")
        stripped = strip_dts_comments(text).lstrip()
        self.assertTrue(stripped.startswith("/dts-v1/;"))
        after_v1 = stripped[len("/dts-v1/;"):].lstrip()
        self.assertTrue(after_v1.startswith("/plugin/;"))

        self.assertIn("#include <dt-bindings/interrupt-controller/irq.h>", text)
        for forbidden in ("glymur-cob.dtsi", "vreg_l15b0", "rpmh_vregs_"):
            self.assertNotIn(forbidden, text)

        for node in (
            "&gmu",
            "&gpu",
            "&tlmm",
            "&i2c9",
            "embedded-controller@70",
            "&lpass_vamacro",
            "&smb2370_l_e2",
            "&tcsr",
            "&usb_0",
            "&usb_0_qmpphy",
            "&usb_1",
            "&usb_1_qmpphy",
            "&usb_2",
            "&usb_2_qmpphy",
            "&usb_hs",
            "&usb_mp",
            "&vreg_l15b_e0",
            "&vreg_l18b_e0",
            "&vreg_l2c_e1",
            "&vreg_l3c_e1",
            "&vreg_l4c_e1",
            "&vreg_l2f_e0",
            "&vreg_l1f_e1",
        ):
            self.assertIn(node, text)

        self.assertIn("ec_int_n_pull_up: ec-int-n-pull-up-state", text)
        self.assertIn("pinctrl-0 = <&ec_int_n_pull_up>;", text)


class TestKernelPatchAndConfigFragment(unittest.TestCase):
    def test_ec_patch_unified_diff_format(self):
        patch_text = EC_PATCH.read_text(encoding="utf-8")
        files = parse_unified_diff(patch_text)
        self.assertEqual(
            set(files.keys()),
            {
                "drivers/platform/arm64/Kconfig",
                "drivers/platform/arm64/lenovo-yoga-slim7x-gen11-ec.c",
            },
        )
        for path, info in files.items():
            self.assertEqual(info["old"], f"a/{path}")
            self.assertEqual(info["new"], f"b/{path}")
            self.assertGreaterEqual(info["hunks"], 1)

        for symbol in (
            "select SND_CTL_LED if SND",
            "SLIM7X11_EC_KBLT_MIC_MUTE",
            "platform::micmute",
            "audio-micmute",
            "devm_led_classdev_register",
        ):
            self.assertIn(symbol, patch_text)

    def test_upstream_sync_config_fragment(self):
        lines = [
            ln.strip()
            for ln in UPSTREAM_CFG.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        ]
        self.assertTrue(lines, "kernel/upstream-sync.txt has no symbols")
        for sym in lines:
            self.assertFalse(sym.startswith("CONFIG_"), f"Unexpected CONFIG_ prefix: {sym}")
            self.assertRegex(sym, r"^[A-Z0-9_]+$", f"Invalid Kconfig symbol: {sym}")
        self.assertEqual(len(lines), len(set(lines)), "Duplicate symbols in upstream-sync.txt")

        for required in (
            "ARM64_PLATFORM_DEVICES",
            "EC_LENOVO_YOGA_SLIM7X_GEN11",
            "HWMON",
            "NEW_LEDS",
            "LEDS_CLASS",
            "LEDS_TRIGGERS",
        ):
            self.assertIn(required, lines)

        for forbidden in ("LEDS_TRIGGER_AUDIO", "INPUT_SPARSEKMAP"):
            self.assertNotIn(forbidden, lines)

        hw_lines = [
            ln.strip()
            for ln in HARDWARE_CFG.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        ]
        for sym in hw_lines:
            self.assertRegex(sym, r"^[A-Z0-9_]+$")

    def test_ec_kconfig_fragment_and_kas_profile(self):
        cfg_lines = [
            ln.strip()
            for ln in EC_KCONFIG_FRAG.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        ]
        self.assertTrue(cfg_lines, "yoga-83qr-ec.cfg has no Kconfig assignments")
        assigned = {}
        for ln in cfg_lines:
            self.assertRegex(ln, r"^CONFIG_[A-Z0-9_]+=y$", f"Expected built-in =y entry: {ln}")
            key, val = ln.split("=", 1)
            self.assertNotIn(key, assigned, f"Duplicate Kconfig assignment: {key}")
            assigned[key] = val

        for required in (
            "CONFIG_ARM64_PLATFORM_DEVICES",
            "CONFIG_EC_LENOVO_YOGA_SLIM7X_GEN11",
            "CONFIG_I2C",
            "CONFIG_I2C_QCOM_GENI",
            "CONFIG_HWMON",
            "CONFIG_INPUT",
            "CONFIG_INPUT_EVDEV",
            "CONFIG_NEW_LEDS",
            "CONFIG_LEDS_CLASS",
            "CONFIG_LEDS_TRIGGERS",
        ):
            self.assertEqual(assigned.get(required), "y", f"Missing {required}=y in {EC_KCONFIG_FRAG}")

        for forbidden in (
            "CONFIG_MODULES",
            "CONFIG_LEDS_TRIGGER_AUDIO",
            "CONFIG_INPUT_SPARSEKMAP",
        ):
            self.assertNotIn(forbidden, assigned)

        disabled = {
            ln.strip()
            for ln in DISABLED_CFG.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        }
        self.assertTrue(set(assigned).isdisjoint(disabled),
                        f"EC fragment enables disabled symbols: {set(assigned) & disabled}")

        kas_text = KAS_YML.read_text(encoding="utf-8")
        try:
            import yaml
        except ImportError:
            yaml = None
        if yaml is not None:
            data = yaml.safe_load(kas_text)
            self.assertEqual(data["header"]["version"], 14)
            self.assertIn("kas/yoga-83qr.yml", data["header"]["includes"])
            self.assertEqual(data["target"], ["sgl-yoga-initramfs"])
        for rel in (
            "kas/yoga-83qr.yml",
            "hardware/mahua-lenovo-yoga-slim7x-gen11.dts",
            "hardware/overlays/yoga-83qr-upstream-sync.dtso",
            "meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-ec.cfg",
            "kernel/patches/0003-platform-arm64-lenovo-yoga-slim7x-gen11-ec.patch",
            "kernel/upstream-sync.txt",
        ):
            self.assertIn(rel, kas_text)
            self.assertTrue((ROOT / rel).is_file(), f"Missing path referenced by {KAS_YML}: {rel}")

    def test_ec_patch_roundtrip_on_upstream_master(self):
        patch_bin = shutil.which("patch")
        if patch_bin is None or len(ROOT.parents) < 2:
            self.skipTest("patch binary or upstream-ref unavailable")
        master_ec = ROOT.parents[1] / "upstream-ref/master/drivers/platform/arm64"
        if not (master_ec / "Kconfig").is_file() or not (master_ec / "lenovo-yoga-slim7x-gen11-ec.c").is_file():
            self.skipTest("upstream-ref/master EC files unavailable")

        with tempfile.TemporaryDirectory(prefix="test_ec_patch_") as td:
            tree = Path(td)
            dest = tree / "drivers/platform/arm64"
            dest.mkdir(parents=True)
            for fname in ("Kconfig", "lenovo-yoga-slim7x-gen11-ec.c"):
                shutil.copy2(master_ec / fname, dest / fname)

            rev = sp.run(
                [patch_bin, "-p1", "-R", "--fuzz=0", "-d", str(tree), "-i", str(EC_PATCH)],
                capture_output=True, text=True,
            )
            self.assertEqual(rev.returncode, 0, rev.stdout + rev.stderr)
            self.assertNotIn("SLIM7X11_EC_KBLT_MIC_MUTE", (dest / "lenovo-yoga-slim7x-gen11-ec.c").read_text())

            fwd = sp.run(
                [patch_bin, "-p1", "--fuzz=0", "-d", str(tree), "-i", str(EC_PATCH)],
                capture_output=True, text=True,
            )
            self.assertEqual(fwd.returncode, 0, fwd.stdout + fwd.stderr)
            self.assertEqual(
                (dest / "lenovo-yoga-slim7x-gen11-ec.c").read_text(),
                (master_ec / "lenovo-yoga-slim7x-gen11-ec.c").read_text(),
            )
            self.assertEqual(
                (dest / "Kconfig").read_text(),
                (master_ec / "Kconfig").read_text(),
            )


class TestEcCtlAndUdevRules(unittest.TestCase):
    def test_sgl_ec_ctl_syntax_and_shebang(self):
        first_line = EC_CTL.read_text(encoding="utf-8").splitlines()[0]
        self.assertEqual(first_line, "#!/bin/sh")
        mode = EC_CTL.stat().st_mode
        self.assertTrue(mode & stat.S_IXUSR, "host/ec/sgl-ec-ctl should be executable")

        sh_bin = shutil.which("sh")
        if sh_bin is None:
            self.skipTest("sh not available on host")
        sp.run([sh_bin, "-n", str(EC_CTL)], check=True)
        bash_bin = shutil.which("bash")
        if bash_bin is not None:
            sp.run([bash_bin, "-n", str(EC_CTL)], check=True)

    def test_udev_rules_format(self):
        rules = EC_RULES.read_text(encoding="utf-8")
        self.assertIn('KERNEL=="platform::kbd_backlight"', rules)
        self.assertIn('DRIVER=="lenovo-yoga-slim7x-gen11-ec"', rules)
        self.assertIn("/bin/chgrp yoga /sys%p/brightness", rules)
        self.assertIn("/bin/chmod g+w /sys%p/brightness", rules)
        self.assertIn("/bin/chgrp yoga /sys%p/fn_lock", rules)
        self.assertIn("/bin/chmod g+w /sys%p/fn_lock", rules)
        self.assertNotIn("micmute", rules)
        self.assertNotIn("hwmon", rules)

    def test_sgl_ec_ctl_mock_sysfs(self):
        sh_bin = shutil.which("sh")
        if sh_bin is None:
            self.skipTest("sh not available on host")

        with tempfile.TemporaryDirectory(prefix="sgl_ec_mock_") as td:
            root = Path(td)
            hwmon = root / "hwmon/hwmon0"
            hwmon.mkdir(parents=True)
            (hwmon / "name").write_text("yoga_slim7x_ec\n")
            (hwmon / "temp1_label").write_text("Charger A\n")
            (hwmon / "temp1_input").write_text("38500\n")
            (hwmon / "temp2_label").write_text("Ambient\n")
            (hwmon / "temp2_input").write_text("-5500\n")
            (hwmon / "fan1_label").write_text("CPU fan\n")
            (hwmon / "fan1_input").write_text("2400\n")

            leds = root / "leds"
            kbd = leds / "platform::kbd_backlight"
            kbd.mkdir(parents=True)
            (kbd / "brightness").write_text("1\n")
            (kbd / "max_brightness").write_text("2\n")

            mic = leds / "platform::micmute"
            mic.mkdir(parents=True)
            (mic / "brightness").write_text("1\n")
            (mic / "max_brightness").write_text("1\n")
            (mic / "trigger").write_text("none [audio-micmute]\n")

            i2c = root / "i2c/9-0070"
            i2c.mkdir(parents=True)
            (i2c / "fn_lock").write_text("0\n")

            glob_cwd = root / "glob_cwd"
            glob_cwd.mkdir()
            for ch in ("a", "u", "d", "i", "o", "m", "n"):
                (glob_cwd / ch).write_text("")

            env = os.environ.copy()
            env["SGL_EC_HWMON_DIR"] = str(root / "hwmon")
            env["SGL_EC_LEDS_DIR"] = str(leds)
            env["SGL_EC_I2C_DIR"] = str(root / "i2c")

            def run_ctl(*args):
                return sp.run(
                    [sh_bin, str(EC_CTL), *args],
                    cwd=glob_cwd, env=env, capture_output=True, text=True,
                )

            res = run_ctl("status")
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("Charger A: 38.5 C", res.stdout)
            self.assertIn("Ambient: -5.5 C", res.stdout)
            self.assertIn("CPU fan: 2400 RPM", res.stdout)
            self.assertIn("kbd_backlight: 1/2", res.stdout)
            self.assertIn("fn_lock: off (0)", res.stdout)
            self.assertIn("micmute: on (brightness=1/1, trigger=audio-micmute)", res.stdout)

            temps = run_ctl("temps")
            self.assertEqual(temps.returncode, 0)
            self.assertIn("Charger A: 38.5 C", temps.stdout)
            self.assertIn("Ambient: -5.5 C", temps.stdout)

            fan = run_ctl("fan")
            self.assertEqual(fan.returncode, 0)
            self.assertIn("CPU fan: 2400 RPM", fan.stdout)

            hwmon_res = run_ctl("hwmon")
            self.assertEqual(hwmon_res.returncode, 0)
            self.assertIn("Charger A: 38.5 C", hwmon_res.stdout)
            self.assertIn("CPU fan: 2400 RPM", hwmon_res.stdout)

            self.assertEqual(run_ctl("kbd", "get").stdout.strip(), "1")
            self.assertEqual(run_ctl("kbd", "up").returncode, 0)
            self.assertEqual((kbd / "brightness").read_text().strip(), "2")
            self.assertEqual(run_ctl("kbd", "up").returncode, 0)
            self.assertEqual((kbd / "brightness").read_text().strip(), "2")
            self.assertEqual(run_ctl("kbd", "down").returncode, 0)
            self.assertEqual((kbd / "brightness").read_text().strip(), "1")
            self.assertEqual(run_ctl("kbd", "off").returncode, 0)
            self.assertEqual((kbd / "brightness").read_text().strip(), "0")
            self.assertEqual(run_ctl("kbd", "low").returncode, 0)
            self.assertEqual((kbd / "brightness").read_text().strip(), "1")
            self.assertEqual(run_ctl("kbd", "max").returncode, 0)
            self.assertEqual((kbd / "brightness").read_text().strip(), "2")
            self.assertEqual(run_ctl("kbd", "cycle").returncode, 0)
            self.assertEqual((kbd / "brightness").read_text().strip(), "0")
            self.assertEqual(run_ctl("kbd", "badval").returncode, 2)

            self.assertEqual(run_ctl("fn-lock", "get").stdout.strip(), "0")
            toggle = run_ctl("fn-lock", "toggle")
            self.assertEqual(toggle.returncode, 0)
            self.assertEqual(toggle.stdout.strip(), "1")
            self.assertEqual((i2c / "fn_lock").read_text().strip(), "1")
            self.assertEqual(run_ctl("fn-lock", "off").returncode, 0)
            self.assertEqual((i2c / "fn_lock").read_text().strip(), "0")
            self.assertEqual(run_ctl("fn-lock", "on").returncode, 0)
            self.assertEqual((i2c / "fn_lock").read_text().strip(), "1")
            self.assertEqual(run_ctl("fn-lock", "badval").returncode, 2)

            mic_res = run_ctl("micmute")
            self.assertEqual(mic_res.returncode, 0)
            self.assertIn("trigger=audio-micmute", mic_res.stdout)
            self.assertEqual(run_ctl("micmute", "1").returncode, 2)
            self.assertEqual(run_ctl("help").returncode, 0)
            self.assertEqual(run_ctl("no-such-cmd").returncode, 2)


class TestRealDtCompilationAndAudit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = runpy.run_path(str(BUILD_DT_SCRIPT))
        cls.audit_v12 = runpy.run_path(str(ROOT / "scripts/audit-v12.py"))
        cls.env = cls.mod["build_tool_env"]()
        try:
            cls.dtc = cls.mod["find_tool"](("dtc",), cls.env)
        except ValueError as exc:
            raise unittest.SkipTest(f"dtc absent on host: {exc}")
        for tool_names in (("fdtoverlay",), ("cpp-13", "cpp", "gcc"), ("fdtget",)):
            try:
                cls.mod["find_tool"](tool_names, cls.env)
            except ValueError as exc:
                raise unittest.SkipTest(f"DT helper tool absent on host: {exc}")
        try:
            cls.linux_src = cls.mod["resolve_linux_src"]()
        except ValueError as exc:
            raise unittest.SkipTest(f"Linux v7.4 DTS headers unavailable: {exc}")

    def _assert_dtb_safety(self, dtb_path):
        props = self.audit_v12["nodes"](dtb_path.read_bytes())
        self.audit_v12["audit"](props)

        for path, node in props.items():
            if "/thermal-zones/" in path and node.get("type") == b"critical\0":
                temp_mc = struct.unpack(">I", node["temperature"])[0]
                self.assertLessEqual(temp_mc, 115000, f"Thermal critical trip > 115 C at {path}")
                self.assertGreaterEqual(temp_mc, 75000, f"Thermal critical trip < 75 C at {path}")

            for key in ("regulator-min-microvolt", "regulator-max-microvolt"):
                if key in node and len(node[key]) == 4:
                    uv = struct.unpack(">I", node[key])[0]
                    self.assertLessEqual(uv, 5500000, f"Out-of-range {key}={uv} at {path}")
            if "regulator-min-microvolt" in node and "regulator-max-microvolt" in node:
                lo = struct.unpack(">I", node["regulator-min-microvolt"])[0]
                hi = struct.unpack(">I", node["regulator-max-microvolt"])[0]
                self.assertLessEqual(lo, hi, f"Inverted regulator bounds at {path}")

        return props

    def test_standalone_dts_compiles_and_passes_audit(self):
        with tempfile.TemporaryDirectory(prefix="test_mahua_standalone_") as td:
            out_dtb = Path(td) / "mahua-standalone.dtb"
            built = self.mod["build_dtb"](
                Path(td) / "stage",
                dts=STANDALONE_DTS,
                linux_src=self.linux_src,
                dtc=self.dtc,
                out_dtb=out_dtb,
            )
            self.assertEqual(built, out_dtb)
            props = self._assert_dtb_safety(out_dtb)
            ec_path = "/soc@0/geniqup@ac0000/i2c@a84000/embedded-controller@70"
            self.assertIn(ec_path, props)
            self.assertEqual(props[ec_path]["compatible"], b"lenovo,yoga-slim7x-gen11-ec\0")

    def test_v74_base_plus_overlay_compiles_and_passes_audit(self):
        with tempfile.TemporaryDirectory(prefix="test_mahua_overlay_") as td:
            out_dtb = Path(td) / "mahua-merged.dtb"
            built = self.mod["build_dtb"](
                Path(td) / "stage",
                base_v74=True,
                overlay=OVERLAY_DTSO,
                linux_src=self.linux_src,
                dtc=self.dtc,
                out_dtb=out_dtb,
            )
            self.assertEqual(built, out_dtb)
            props = self._assert_dtb_safety(out_dtb)
            ec_path = "/soc@0/geniqup@ac0000/i2c@a84000/embedded-controller@70"
            self.assertIn(ec_path, props)
            self.assertEqual(props[ec_path]["compatible"], b"lenovo,yoga-slim7x-gen11-ec\0")
            pull_up_node = "/soc@0/pinctrl@f100000/ec-int-n-pull-up-state"
            self.assertIn(pull_up_node, props)
            self.assertIn("bias-pull-up", props[pull_up_node])
            self.assertEqual(props[ec_path]["pinctrl-0"], props[pull_up_node]["phandle"])
            self.assertEqual(
                props["/soc@0/gpu@3d00000"]["compatible"],
                b"qcom,adreno-44060000\0qcom,adreno\0",
            )
            self.assertEqual(
                props["/soc@0/gmu@3d6c000"]["compatible"],
                b"qcom,adreno-gmu-x285.0\0qcom,adreno-gmu\0",
            )
            self.assertEqual(
                props["/soc@0/arbiter@c400000/spmi@c448000/pmic@b"]["status"],
                b"okay\0",
            )
            self.assertIn("vdd-micb-supply", props["/soc@0/codec@7660000"])
            for usb_path in (
                "/soc@0/usb@a600000",
                "/soc@0/usb@a800000",
                "/soc@0/usb@a000000",
                "/soc@0/usb@a200000",
                "/soc@0/usb@a400000",
            ):
                self.assertIn("snps,resume-hs-terminations", props[usb_path])
            self.assertIn("regulator-always-on", props["/soc@0/rsc@18900000/regulators-0/ldo15"])
            self.assertIn("regulator-always-on", props["/soc@0/rsc@18900000/regulators-0/ldo18"])
            self.assertIn("regulator-boot-on", props["/soc@0/rsc@18900000/regulators-1/ldo4"])
            for reg_path, expected_uv in (
                ("/soc@0/rsc@18900000/regulators-1/ldo2", 1216000),
                ("/soc@0/rsc@18900000/regulators-1/ldo3", 952000),
                ("/soc@0/rsc@18900000/regulators-2/ldo2", 944000),
                ("/soc@0/rsc@18900000/regulators-3/ldo1", 904000),
            ):
                self.assertEqual(
                    struct.unpack(">I", props[reg_path]["regulator-min-microvolt"])[0],
                    expected_uv,
                )
                self.assertEqual(
                    struct.unpack(">I", props[reg_path]["regulator-max-microvolt"])[0],
                    expected_uv,
                )

    def test_shallow_checkout_root_handling(self):
        globs = self.mod["swarm_root"].__globals__
        orig_root = globs["ROOT"]
        try:
            globs["ROOT"] = Path("/repo")
            self.assertIsNone(self.mod["swarm_root"]())
            self.assertIsInstance(self.mod["build_tool_env"](), dict)
            with self.assertRaises(ValueError):
                self.mod["resolve_linux_src"]("/nonexistent-linux-src")
        finally:
            globs["ROOT"] = orig_root


if __name__ == "__main__":
    unittest.main()
