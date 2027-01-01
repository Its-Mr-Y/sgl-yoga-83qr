"""Tests for battery/deep-idle PM kernel policy, overlays, and sgl-power."""
import os
from pathlib import Path
import re
import runpy
import shutil
import signal
import stat
import struct
import subprocess as sp
import tempfile
import time
import unittest
from unittest.mock import patch


REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
KERNEL = REPO / "kernel"
OVERLAYS = REPO / "hardware" / "overlays"
POWER_DIR = REPO / "host" / "power"

pm = runpy.run_path(str(SCRIPTS / "pm-kernel.py"))
hw = pm["hw"]
v1 = pm["v1"]
mahua = runpy.run_path(str(SCRIPTS / "mahua.py"))
audit_v12 = runpy.run_path(str(SCRIPTS / "audit-v12.py"))

BASE_CMDLINE = (
    '"dtb=/YOGA.DTB initrd=/INITRD.GZ acpi=off rdinit=/init console=tty0 '
    'loglevel=7 panic=0 clk_ignore_unused pd_ignore_unused regulator_ignore_unused '
    'efi=noruntime,debug earlycon=efifb keep_bootcon ignore_loglevel printk.time=1 '
    'systemd.unit=graphical.target systemd.show_status=yes '
    'systemd.log_target=console systemd.log_color=0"'
)
BASE_BOARD_SHA = "daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c"

TOOLS_ROOT = REPO.parent.parent / "tools" / "root"
UPSTREAM_V74 = REPO.parent.parent / "upstream-ref" / "v7.4"


def _tool_env():
    env = os.environ.copy()
    if (TOOLS_ROOT / "usr" / "bin").is_dir():
        env["PATH"] = f"{TOOLS_ROOT}/usr/bin:{TOOLS_ROOT}/bin:{env.get('PATH', '')}"
        extra_ld = f"{TOOLS_ROOT}/usr/lib/x86_64-linux-gnu:{TOOLS_ROOT}/usr/lib"
        ld = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = f"{extra_ld}:{ld}" if ld else extra_ld
    return env


def _has_dt_toolchain():
    env = _tool_env()
    return (
        UPSTREAM_V74.is_dir()
        and all(shutil.which(cmd, path=env.get("PATH")) for cmd in ("cpp-13", "dtc", "fdtoverlay"))
    )


def _hw_config(*extra):
    lines = ["CONFIG_PCI=y", "CONFIG_CMDLINE_FORCE=y", f"CONFIG_CMDLINE={BASE_CMDLINE}"]
    for key in dict.fromkeys((*hw["ADD"], *hw["SELECTED"], *extra)):
        lines.append(f"CONFIG_{key}=y")
    return "\n".join(lines) + "\n"


def _pm_config(stage=1, virtual=False, extra=()):
    base = _hw_config(*((hw["VM"] if virtual else ()) + tuple(extra)))
    lines = []
    seen = set()
    for line in base.splitlines():
        key = line.split("=", 1)[0]
        if virtual and key == "CONFIG_CMDLINE_FORCE":
            continue
        if key == "CONFIG_CMDLINE":
            if virtual:
                lines.append('CONFIG_CMDLINE=""')
            else:
                lines.append(f'CONFIG_CMDLINE="{pm["build_cmdline"](BASE_CMDLINE, stage)}"')
            seen.add(key)
            continue
        lines.append(line)
        seen.add(key)
    for key in pm["PM_ADD"]:
        cfg_key = f"CONFIG_{key}"
        if cfg_key not in seen:
            lines.append(f"{cfg_key}=y")
            seen.add(cfg_key)
    return "\n".join(lines) + "\n"


def _fake_efi_image(cmdline):
    return b"MZ" + b"\x00" * 126 + (cmdline.strip('"') + "\0").encode("utf-16le")


class BatteryPmConfigTests(unittest.TestCase):
    def test_battery_pm_txt_contract(self):
        raw_lines = (KERNEL / "battery-pm.txt").read_text().splitlines()
        symbols = [
            line.split("#", 1)[0].strip()
            for line in raw_lines
            if line.split("#", 1)[0].strip()
        ]
        self.assertEqual(tuple(symbols), pm["PM_ADD"])
        self.assertEqual(len(symbols), len(set(symbols)))
        for sym in symbols:
            self.assertFalse(sym.startswith("CONFIG_"), sym)
            self.assertNotIn("=", sym)
            self.assertRegex(sym, r"^[A-Z0-9_]+$")

        expected = {
            "PM", "SUSPEND", "PM_SLEEP", "WQ_POWER_EFFICIENT_DEFAULT",
            "NO_HZ_IDLE", "CPU_IDLE", "ARM_PSCI_CPUIDLE", "ARM_PSCI_CPUIDLE_DOMAIN",
            "CPU_FREQ", "CPU_FREQ_GOV_SCHEDUTIL", "CPU_FREQ_GOV_POWERSAVE",
            "CPU_FREQ_DEFAULT_GOV_SCHEDUTIL", "ENERGY_MODEL",
            "PCIEASPM", "PCIEASPM_POWER_SUPERSAVE",
            "DEBUG_FS", "QCOM_STATS",
        }
        self.assertTrue(expected.issubset(set(symbols)))
        self.assertTrue(set(symbols).isdisjoint(pm["PM_OFF"]))
        self.assertNotIn("PM_RUNTIME", symbols)

    def test_battery_cmdline_doc_matches_pm_kernel(self):
        text = (KERNEL / "battery-cmdline.txt").read_text()
        self.assertNotIn("\r", text)
        parsed = {}
        for line in text.splitlines():
            m = re.match(r'^(STAGE[1-4](?:_QUIET)?_CMDLINE)="([^"]+)"$', line.strip())
            if m:
                parsed[m.group(1)] = m.group(2)
        self.assertEqual(
            set(parsed),
            {"STAGE1_CMDLINE", "STAGE2_CMDLINE", "STAGE3_CMDLINE", "STAGE4_CMDLINE", "STAGE4_QUIET_CMDLINE"},
        )
        for stage in (1, 2, 3, 4):
            self.assertEqual(
                parsed[f"STAGE{stage}_CMDLINE"],
                pm["build_cmdline"](BASE_CMDLINE, stage),
            )
        quiet_tokens = parsed["STAGE4_QUIET_CMDLINE"].split()
        for removed in ("clk_ignore_unused", "pd_ignore_unused", "regulator_ignore_unused",
                        "earlycon=efifb", "keep_bootcon"):
            self.assertNotIn(removed, quiet_tokens)
        for kept in ("acpi=off", "dtb=/YOGA.DTB", "initrd=/INITRD.GZ", "rdinit=/init",
                     "pcie_aspm.policy=powersupersave", "nvme_core.default_ps_max_latency_us=5500"):
            self.assertIn(kept, quiet_tokens)

    def test_resolve_stage_and_build_cmdline(self):
        self.assertEqual(pm["resolve_stage"](False, None), 1)
        self.assertEqual(pm["resolve_stage"](True, None), 4)
        for stage in (1, 2, 3, 4):
            self.assertEqual(pm["resolve_stage"](False, stage), stage)
        self.assertEqual(pm["resolve_stage"](True, 4), 4)
        for bad in ((False, 0), (False, 5), (True, 1), (True, 2), (True, 3)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pm["resolve_stage"](*bad)

        s1 = pm["build_cmdline"](BASE_CMDLINE, 1).split()
        s2 = pm["build_cmdline"](BASE_CMDLINE, 2).split()
        s3 = pm["build_cmdline"](BASE_CMDLINE, 3).split()
        s4 = pm["build_cmdline"](BASE_CMDLINE, 4).split()

        for flag in ("clk_ignore_unused", "pd_ignore_unused", "regulator_ignore_unused"):
            self.assertIn(flag, s1)
            self.assertNotIn(flag, s4)
        self.assertIn("clk_ignore_unused", s2)
        self.assertIn("pd_ignore_unused", s2)
        self.assertNotIn("regulator_ignore_unused", s2)
        self.assertIn("clk_ignore_unused", s3)
        self.assertNotIn("pd_ignore_unused", s3)
        self.assertNotIn("regulator_ignore_unused", s3)

        for tokens in (s1, s2, s3, s4):
            self.assertIn("pcie_aspm.policy=powersupersave", tokens)
            self.assertIn("nvme_core.default_ps_max_latency_us=5500", tokens)
            self.assertLess(
                tokens.index("pcie_aspm.policy=powersupersave"),
                tokens.index("efi=noruntime,debug"),
            )
            for keep in ("acpi=off", "dtb=/YOGA.DTB", "initrd=/INITRD.GZ", "rdinit=/init"):
                self.assertIn(keep, tokens)

    def test_validate_policy_and_rejections(self):
        base = _hw_config("PCIEASPM_DEFAULT", "CPU_FREQ_DEFAULT_GOV_PERFORMANCE")
        pm["validate_base"](base, virtual=False)
        for stage in (1, 2, 3, 4):
            cfg = _pm_config(stage=stage)
            pm["validate"](cfg, base, virtual=False, stage=stage)

        vm_base = _hw_config(*hw["VM"]).replace("CONFIG_CMDLINE_FORCE=y\n", "")
        pm["validate_base"](vm_base, virtual=True)
        vm_cfg = _pm_config(virtual=True)
        pm["validate"](vm_cfg, vm_base, virtual=True)

        cfg1 = _pm_config(stage=1)
        for sym in pm["PM_ADD"]:
            with self.subTest(missing=sym), self.assertRaises(ValueError):
                pm["validate"](cfg1.replace(f"CONFIG_{sym}=y\n", ""), base, stage=1)

        for off in ("ACPI", "HIBERNATION", "PCIEASPM_DEFAULT", "MODULES", "ATA"):
            with self.subTest(forbidden=off), self.assertRaises(ValueError):
                pm["validate"](cfg1 + f"CONFIG_{off}=y\n", base, stage=1)

        bad_cases = (
            cfg1 + "CONFIG_EXTRA=m\n",
            cfg1 + "CONFIG_PM=y\n",
            cfg1.replace("pcie_aspm.policy=powersupersave ", ""),
            cfg1.replace("nvme_core.default_ps_max_latency_us=5500 ", ""),
            cfg1.replace("acpi=off", "acpi=on"),
            cfg1.replace("dtb=/YOGA.DTB ", ""),
            _pm_config(stage=1),  # invalid when validated as stage 2/4
        )
        for bad in bad_cases[:-1]:
            with self.assertRaises(ValueError):
                pm["validate"](bad, base, stage=1)
        with self.assertRaises(ValueError):
            pm["validate"](bad_cases[-1], base, stage=4)
        with self.assertRaises(ValueError):
            pm["validate"](_pm_config(stage=4), base, stage=1)
        with self.assertRaises(ValueError):
            pm["validate"](vm_cfg.replace('CONFIG_CMDLINE=""', 'CONFIG_CMDLINE="x"'), vm_base, virtual=True)

    def test_simulated_build(self):
        base = _hw_config()
        stage4_cfg = _pm_config(stage=4)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            src = work / "linux-7.4"
            src.mkdir()
            src_cfg = work / "hw.config"
            src_cfg.write_text(base)
            obj = work / "pm-yoga"
            calls = []

            def fake_run(*args):
                cfg_file = obj / ".config"
                if args[0] == "bash":
                    self.assertEqual(args[1:4], (src / "scripts/config", "--file", cfg_file))
                    self.assertIn("--enable", args)
                    self.assertIn("QCOM_STATS", args)
                    self.assertIn("--disable", args)
                    self.assertIn("PCIEASPM_DEFAULT", args)
                    return
                calls.append(args[-1])
                if args[-1] == "olddefconfig":
                    cfg_file.write_text(stage4_cfg)
                elif args[-1] == "Image":
                    img = obj / "arch/arm64/boot/Image"
                    img.parent.mkdir(parents=True, exist_ok=True)
                    img.write_bytes(_fake_efi_image(pm["build_cmdline"](BASE_CMDLINE, 4)))

            with patch.dict(pm["build"].__globals__, WORK=work, SRC=src, run=fake_run), \
                    patch.dict(v1, source=lambda: None), \
                    patch.dict(hw, patch_source=lambda: None):
                img = pm["build"](src_cfg, virtual=False, power_gating=True)
                self.assertTrue(img.is_file())
                self.assertEqual(calls, ["olddefconfig", "Image"])


class SglPowerTests(unittest.TestCase):
    SCRIPT = POWER_DIR / "sgl-power"

    def _make_mock_root(self, tmp: Path, *, ac_online="0", bat_status="Discharging",
                        brightness="900", max_brightness="1000"):
        sys_root = tmp / "sys"
        proc_root = tmp / "proc"
        run_dir = tmp / "run"
        debug_root = sys_root / "kernel" / "debug"
        bin_dir = tmp / "bin"
        for d in (
            sys_root / "class" / "power_supply" / "qcom-battmgr-bat",
            sys_root / "class" / "power_supply" / "ucsi-source-psy-0",
            sys_root / "devices" / "system" / "cpu" / "cpufreq" / "policy0",
            sys_root / "devices" / "system" / "cpu" / "cpufreq" / "policy6",
            sys_root / "devices" / "system" / "cpu" / "cpu0" / "cpuidle" / "state0",
            sys_root / "devices" / "system" / "cpu" / "cpu0" / "cpuidle" / "state1",
            sys_root / "module" / "pcie_aspm" / "parameters",
            sys_root / "bus" / "pci" / "devices" / "0000:04:00.0" / "power",
            sys_root / "bus" / "pci" / "devices" / "0000:05:00.0" / "power",
            sys_root / "module" / "nvme_core" / "parameters",
            sys_root / "class" / "nvme" / "nvme0" / "device" / "power",
            sys_root / "class" / "net" / "wlan0" / "wireless",
            sys_root / "module" / "usbcore" / "parameters",
            sys_root / "bus" / "usb" / "devices" / "1-1" / "power",
            sys_root / "bus" / "usb" / "devices" / "1-2" / "power",
            sys_root / "bus" / "usb" / "devices" / "1-2:1.0",
            sys_root / "class" / "backlight" / "edp-backlight",
            sys_root / "module" / "workqueue" / "parameters",
            debug_root / "qcom_stats",
            proc_root / "sys" / "vm",
            run_dir,
            bin_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

        bat = sys_root / "class" / "power_supply" / "qcom-battmgr-bat"
        (bat / "type").write_text("Battery\n")
        (bat / "status").write_text(f"{bat_status}\n")
        (bat / "capacity").write_text("75\n")
        (bat / "power_now").write_text("6500000\n")
        (bat / "voltage_now").write_text("15400000\n")
        (bat / "current_now").write_text("422078\n")
        (bat / "energy_now").write_text("52500000\n")
        (bat / "energy_full").write_text("70000000\n")
        (bat / "temp").write_text("295\n")
        (bat / "cycle_count").write_text("12\n")

        ac = sys_root / "class" / "power_supply" / "ucsi-source-psy-0"
        (ac / "type").write_text("USB\n")
        (ac / "online").write_text(f"{ac_online}\n")

        for pol, cpus, cmax in (("policy0", "0 1 2 3 4 5", "3417600"), ("policy6", "6 7 8 9 10 11", "4032000")):
            pdir = sys_root / "devices" / "system" / "cpu" / "cpufreq" / pol
            (pdir / "related_cpus").write_text(f"{cpus}\n")
            (pdir / "scaling_available_governors").write_text("conservative ondemand userspace powersave performance schedutil\n")
            (pdir / "scaling_governor").write_text("schedutil\n")
            (pdir / "cpuinfo_min_freq").write_text("300000\n")
            (pdir / "cpuinfo_max_freq").write_text(f"{cmax}\n")
            (pdir / "scaling_max_freq").write_text(f"{cmax}\n")
            (pdir / "scaling_cur_freq").write_text("1200000\n")

        (sys_root / "devices" / "system" / "cpu" / "cpuidle").mkdir(parents=True, exist_ok=True)
        (sys_root / "devices" / "system" / "cpu" / "cpuidle" / "current_governor").write_text("teo\n")
        for st in ("state0", "state1"):
            (sys_root / "devices" / "system" / "cpu" / "cpu0" / "cpuidle" / st / "disable").write_text("1\n")

        (sys_root / "module" / "pcie_aspm" / "parameters" / "policy").write_text("[default] performance powersave powersupersave\n")
        for dev in ("0000:04:00.0", "0000:05:00.0"):
            (sys_root / "bus" / "pci" / "devices" / dev / "power" / "control").write_text("on\n")

        (sys_root / "module" / "nvme_core" / "parameters" / "default_ps_max_latency_us").write_text("0\n")
        nvme_dev = sys_root / "class" / "nvme" / "nvme0"
        (nvme_dev / "model").write_text("SAMSUNG MZVL81T0HELB-00BL2\n")
        (nvme_dev / "device" / "power" / "control").write_text("on\n")
        (nvme_dev / "device" / "power" / "runtime_status").write_text("active\n")

        (sys_root / "module" / "usbcore" / "parameters" / "autosuspend").write_text("2\n")
        for udev in ("1-1", "1-2"):
            upow = sys_root / "bus" / "usb" / "devices" / udev / "power"
            (upow / "control").write_text("on\n")
            (upow / "autosuspend_delay_ms").write_text("2000\n")
            (upow / "runtime_status").write_text("active\n")
        (sys_root / "bus" / "usb" / "devices" / "1-2:1.0" / "bInterfaceClass").write_text("03\n")

        bl = sys_root / "class" / "backlight" / "edp-backlight"
        (bl / "brightness").write_text(f"{brightness}\n")
        (bl / "max_brightness").write_text(f"{max_brightness}\n")

        (proc_root / "uptime").write_text("100.00 900.00\n")
        (proc_root / "sys" / "vm" / "dirty_writeback_centisecs").write_text("500\n")
        (proc_root / "sys" / "vm" / "laptop_mode").write_text("0\n")
        (sys_root / "module" / "workqueue" / "parameters" / "power_efficient").write_text("N\n")

        (debug_root / "qcom_stats" / "cxsd").write_text("Count: 15\nAccumulated Duration: 576000000\n")
        (debug_root / "qcom_stats" / "aosd").write_text("Count: 4\nAccumulated Duration: 192000000\n")
        (debug_root / "qcom_stats" / "ddr").write_text("Count: 22\nAccumulated Duration: 768000000\n")

        iw_log = tmp / "iw.log"
        iw_state = tmp / "iw.state"
        iw_state.write_text("Power save: off\n")
        iw_bin = bin_dir / "iw"
        iw_bin.write_text(
            "#!/bin/sh\n"
            f'printf "%s\\n" "$*" >> "{iw_log}"\n'
            'if [ "$3" = "set" ] && [ "$4" = "power_save" ]; then\n'
            f'  printf "Power save: %s\\n" "$5" > "{iw_state}"\n'
            '  exit 0\n'
            'fi\n'
            'if [ "$3" = "get" ] && [ "$4" = "power_save" ]; then\n'
            f'  cat "{iw_state}"\n'
            '  exit 0\n'
            'fi\n'
            'exit 0\n'
        )
        iw_bin.chmod(0o755)

        env = os.environ.copy()
        env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
        env["SGL_POWER_SYS_ROOT"] = str(sys_root)
        env["SGL_POWER_PROC_ROOT"] = str(proc_root)
        env["SGL_POWER_RUN_DIR"] = str(run_dir)
        env["SGL_POWER_DEBUGFS"] = str(debug_root)
        env["SGL_POWER_CONF"] = str(tmp / "nonexistent-conf")
        return {
            "sys": sys_root,
            "proc": proc_root,
            "run": run_dir,
            "iw_log": iw_log,
            "env": env,
        }

    def test_shell_syntax_and_file_hygiene(self):
        raw = self.SCRIPT.read_bytes()
        self.assertNotIn(b"\r\n", raw, "sgl-power must use Unix LF line endings")
        mode = self.SCRIPT.stat().st_mode
        self.assertTrue(mode & stat.S_IXUSR, "sgl-power should be executable")
        for shell in ("sh", "bash", "dash"):
            if shutil.which(shell):
                res = sp.run([shell, "-n", str(self.SCRIPT)], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, f"{shell} -n failed: {res.stderr}")

        for helper in ("sgl-power.service", "90-sgl-power.rules", "README.md"):
            p = POWER_DIR / helper
            self.assertTrue(p.is_file(), helper)
            self.assertNotIn(b"\r\n", p.read_bytes(), helper)

        service_text = (POWER_DIR / "sgl-power.service").read_text()
        self.assertIn("ExecReload=/bin/kill -HUP $MAINPID", service_text)
        self.assertIn("RuntimeDirectoryPreserve=yes", service_text)

    def test_cli_help_and_error_exit_codes(self):
        ok = sp.run([str(self.SCRIPT), "--help"], capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0)
        self.assertIn("ultra-battery", ok.stdout)
        self.assertIn("status", ok.stdout)

        for bad_args in (["--dry-run"], ["--bogus"], ["unknown-cmd"], []):
            res = sp.run([str(self.SCRIPT), *bad_args], capture_output=True, text=True)
            self.assertEqual(res.returncode, 2, bad_args)

    def test_profiles_auto_and_status_on_mock_sysfs(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            mock = self._make_mock_root(tmp, ac_online="0", brightness="900", max_brightness="1000")
            sys_root, proc_root, run_dir, env = mock["sys"], mock["proc"], mock["run"], mock["env"]

            # 1. ultra-battery
            res = sp.run([str(self.SCRIPT), "ultra-battery"], env=env, capture_output=True, text=True, check=True)
            self.assertIn("Applied profile 'ultra-battery'", res.stdout)
            self.assertEqual((run_dir / "profile").read_text().strip(), "ultra-battery")
            self.assertEqual((sys_root / "devices/system/cpu/cpufreq/policy0/scaling_governor").read_text().strip(), "powersave")
            self.assertEqual((sys_root / "devices/system/cpu/cpufreq/policy0/scaling_max_freq").read_text().strip(), str(3417600 * 70 // 100))
            self.assertEqual((sys_root / "devices/system/cpu/cpufreq/policy6/scaling_max_freq").read_text().strip(), str(4032000 * 70 // 100))
            self.assertEqual((sys_root / "devices/system/cpu/cpu0/cpuidle/state0/disable").read_text().strip(), "0")
            self.assertEqual((sys_root / "module/pcie_aspm/parameters/policy").read_text().strip(), "powersupersave")
            self.assertEqual((sys_root / "bus/pci/devices/0000:04:00.0/power/control").read_text().strip(), "auto")
            self.assertEqual((sys_root / "module/nvme_core/parameters/default_ps_max_latency_us").read_text().strip(), "25000")
            self.assertEqual((sys_root / "class/nvme/nvme0/device/power/control").read_text().strip(), "auto")
            self.assertEqual((sys_root / "bus/usb/devices/1-1/power/control").read_text().strip(), "auto")
            self.assertEqual((sys_root / "bus/usb/devices/1-1/power/autosuspend_delay_ms").read_text().strip(), "1000")
            # USB HID device must stay 'on'
            self.assertEqual((sys_root / "bus/usb/devices/1-2/power/control").read_text().strip(), "on")
            # OLED brightness capped from 900 -> 450
            self.assertEqual((sys_root / "class/backlight/edp-backlight/brightness").read_text().strip(), "450")
            self.assertEqual((proc_root / "sys/vm/dirty_writeback_centisecs").read_text().strip(), "6000")
            self.assertEqual((proc_root / "sys/vm/laptop_mode").read_text().strip(), "5")
            self.assertEqual((sys_root / "module/workqueue/parameters/power_efficient").read_text().strip(), "Y")
            self.assertIn("dev wlan0 set power_save off", mock["iw_log"].read_text())

            # 2. OLED cap never raises brightness; restore sysfs-style ASPM policy list before transition
            (sys_root / "module/pcie_aspm/parameters/policy").write_text(
                "default performance powersave [powersupersave]\n"
            )
            (sys_root / "class/backlight/edp-backlight/brightness").write_text("200\n")
            sp.run([str(self.SCRIPT), "balanced", "--quiet"], env=env, check=True)
            self.assertEqual((sys_root / "class/backlight/edp-backlight/brightness").read_text().strip(), "200")
            self.assertEqual((sys_root / "devices/system/cpu/cpufreq/policy0/scaling_governor").read_text().strip(), "schedutil")
            self.assertEqual((sys_root / "devices/system/cpu/cpufreq/policy0/scaling_max_freq").read_text().strip(), "3417600")
            self.assertEqual((sys_root / "module/pcie_aspm/parameters/policy").read_text().strip(), "powersave")
            self.assertEqual((sys_root / "module/nvme_core/parameters/default_ps_max_latency_us").read_text().strip(), "5500")
            self.assertEqual((sys_root / "bus/usb/devices/1-1/power/autosuspend_delay_ms").read_text().strip(), "2000")
            self.assertEqual((sys_root / "bus/usb/devices/1-2/power/control").read_text().strip(), "on")

            # 3. performance
            (sys_root / "module/pcie_aspm/parameters/policy").write_text(
                "default performance [powersave] powersupersave\n"
            )
            sp.run([str(self.SCRIPT), "performance", "--quiet"], env=env, check=True)
            self.assertEqual((sys_root / "devices/system/cpu/cpufreq/policy6/scaling_governor").read_text().strip(), "performance")
            self.assertEqual((sys_root / "module/pcie_aspm/parameters/policy").read_text().strip(), "performance")
            self.assertEqual((sys_root / "bus/pci/devices/0000:05:00.0/power/control").read_text().strip(), "on")
            self.assertEqual((sys_root / "module/nvme_core/parameters/default_ps_max_latency_us").read_text().strip(), "0")
            self.assertEqual((sys_root / "class/nvme/nvme0/device/power/control").read_text().strip(), "on")
            self.assertEqual((sys_root / "bus/usb/devices/1-1/power/control").read_text().strip(), "on")
            self.assertEqual((sys_root / "module/workqueue/parameters/power_efficient").read_text().strip(), "N")
            self.assertIn("dev wlan0 set power_save off", mock["iw_log"].read_text())

            # 4. auto & --if-changed
            (sys_root / "module/pcie_aspm/parameters/policy").write_text(
                "default [performance] powersave powersupersave\n"
            )
            (sys_root / "class/power_supply/ucsi-source-psy-0/online").write_text("0\n")
            sp.run([str(self.SCRIPT), "auto", "--quiet"], env=env, check=True)
            self.assertEqual((run_dir / "profile").read_text().strip(), "ultra-battery")
            self.assertEqual((run_dir / "power-source").read_text().strip(), "battery")
            self.assertEqual((sys_root / "module/pcie_aspm/parameters/policy").read_text().strip(), "powersupersave")

            # Mutate a knob to verify --if-changed skips re-applying when source didn't change
            (sys_root / "module/nvme_core/parameters/default_ps_max_latency_us").write_text("1234\n")
            sp.run([str(self.SCRIPT), "auto", "--if-changed", "--quiet"], env=env, check=True)
            self.assertEqual((sys_root / "module/nvme_core/parameters/default_ps_max_latency_us").read_text().strip(), "1234")

            # Flip to AC -> --if-changed detects transition and applies balanced
            (sys_root / "module/pcie_aspm/parameters/policy").write_text(
                "default performance powersave [powersupersave]\n"
            )
            (sys_root / "class/power_supply/ucsi-source-psy-0/online").write_text("1\n")
            sp.run([str(self.SCRIPT), "auto", "--if-changed", "--quiet"], env=env, check=True)
            self.assertEqual((run_dir / "profile").read_text().strip(), "balanced")
            self.assertEqual((run_dir / "power-source").read_text().strip(), "ac")
            self.assertEqual((sys_root / "module/nvme_core/parameters/default_ps_max_latency_us").read_text().strip(), "5500")
            self.assertEqual((sys_root / "module/pcie_aspm/parameters/policy").read_text().strip(), "powersave")

            # 5. status output
            st = sp.run([str(self.SCRIPT), "status"], env=env, capture_output=True, text=True, check=True)
            for snippet in (
                "Profile:   balanced (power source: ac",
                "qcom-battmgr-bat  75% (Discharging)  power=6.50 W",
                "cxsd     count=15       residency=30.00s (30.0% of uptime)",
                "aosd     count=4        residency=10.00s (10.0% of uptime)",
                "ddr      count=22       residency=40.00s (40.0% of uptime)",
                "policy0",
                "policy6",
                "NVMe nvme0",
                "wlan0 power_save=off",
                "OLED:      edp-backlight 200/1000 (20%)",
            ):
                self.assertIn(snippet, st.stdout)

    def test_concurrent_auto_and_daemon_signals(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            mock = self._make_mock_root(tmp, ac_online="0", brightness="900", max_brightness="1000")
            sys_root, run_dir, env = mock["sys"], mock["run"], mock["env"]

            # Concurrent auto --if-changed invocations must serialize cleanly via flock & atomic writes
            procs = [
                sp.Popen([str(self.SCRIPT), "auto", "--if-changed", "--quiet"],
                         env=env, stdout=sp.PIPE, stderr=sp.PIPE, text=True)
                for _ in range(6)
            ]
            for p in procs:
                out, err = p.communicate(timeout=10)
                self.assertEqual(p.returncode, 0, err or out)
            self.assertEqual((run_dir / "profile").read_text().strip(), "ultra-battery")
            self.assertEqual((run_dir / "power-source").read_text().strip(), "battery")
            self.assertEqual(list(run_dir.glob("*.tmp.*")), [])

            # Daemon: invalid poll interval falls back safely, SIGHUP reloads conf, SIGTERM exits promptly
            (run_dir / "profile").unlink(missing_ok=True)
            (run_dir / "power-source").unlink(missing_ok=True)
            conf = tmp / "sgl-power.conf"
            conf.write_text("SGL_POWER_POLL_INTERVAL=0\nSGL_POWER_BAT_PROFILE=ultra-battery\n")
            daemon_env = env.copy()
            daemon_env["SGL_POWER_CONF"] = str(conf)
            proc = sp.Popen(
                [str(self.SCRIPT), "daemon", "--quiet"],
                env=daemon_env,
                stdout=sp.PIPE,
                stderr=sp.PIPE,
                text=True,
                start_new_session=True,
            )
            try:
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline and not (run_dir / "profile").is_file():
                    time.sleep(0.05)
                self.assertEqual((run_dir / "profile").read_text().strip(), "ultra-battery")

                # Update config and send SIGHUP; daemon must reload without waiting 60s
                conf.write_text("SGL_POWER_POLL_INTERVAL=30\nSGL_POWER_BAT_PROFILE=balanced\n")
                (sys_root / "module/pcie_aspm/parameters/policy").write_text(
                    "default performance powersave [powersupersave]\n"
                )
                proc.send_signal(signal.SIGHUP)
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if (run_dir / "profile").read_text().strip() == "balanced":
                        break
                    time.sleep(0.05)
                self.assertEqual((run_dir / "profile").read_text().strip(), "balanced")
                self.assertIsNone(proc.poll())
            finally:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGTERM)
                _, stderr = proc.communicate(timeout=5)
            self.assertEqual(proc.returncode, 0, stderr)
            self.assertIn("invalid SGL_POWER_POLL_INTERVAL", stderr)


    def test_ucsi_not_charging_online_does_not_report_ac(self):
        with tempfile.TemporaryDirectory() as td:
            mock = self._make_mock_root(Path(td), ac_online="1", bat_status="Discharging")
            # Real-silicon Yoga 83QR quirk: ucsi-source-psy reports online=1 + status=Not charging on battery
            (mock["sys"] / "class/power_supply/ucsi-source-psy-0/status").write_text("Not charging\n")
            res = sp.run([str(self.SCRIPT), "status"], env=mock["env"], capture_output=True, text=True, check=True)
            self.assertIn("power source: battery", res.stdout)
            self.assertIn("power=6.50 W", res.stdout)

    def test_wifi_power_save_opt_in_env(self):
        with tempfile.TemporaryDirectory() as td:
            mock = self._make_mock_root(Path(td), ac_online="0", bat_status="Discharging")
            env = dict(mock["env"], SGL_POWER_WIFI_PS="on")
            sp.run([str(self.SCRIPT), "ultra-battery", "--quiet"], env=env, check=True)
            self.assertIn("dev wlan0 set power_save on", mock["iw_log"].read_text())


class BatteryOverlayTests(unittest.TestCase):
    WWAN_DTSO = OVERLAYS / "yoga-83qr-disable-wwan.dtso"
    PM_DTSO = OVERLAYS / "yoga-83qr-battery-pm.dtso"

    def test_overlay_static_safety(self):
        from hashlib import sha256

        orig_dts = REPO / "hardware" / "glymur-lenovo-yoga-slim7x.dts"
        self.assertEqual(sha256(orig_dts.read_bytes()).hexdigest(), BASE_BOARD_SHA)

        for dtso in (self.WWAN_DTSO, self.PM_DTSO):
            self.assertTrue(dtso.is_file(), dtso)
            raw = dtso.read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{dtso.name} must use LF line endings")
            txt = raw.decode("utf-8")
            code = re.sub(r"/\*.*?\*/|//[^\n]*", "", txt, flags=re.S)
            self.assertIn("/dts-v1/;", code)
            self.assertIn("/plugin/;", code)
            for forbidden in ("regulator-min-microvolt", "regulator-max-microvolt",
                              "regulator-initial-mode", "trip-point", "gpio-reserved-ranges"):
                self.assertNotIn(forbidden, code, f"{dtso.name} must not alter {forbidden}")

    @unittest.skipUnless(_has_dt_toolchain(), "cpp-13/dtc/fdtoverlay or upstream-ref/v7.4 unavailable")
    def test_compile_and_fdtoverlay_safety(self):
        env = _tool_env()
        qcom = UPSTREAM_V74 / "arch/arm64/boot/dts/qcom"
        inc = UPSTREAM_V74 / "include"
        orig_dts = REPO / "hardware" / "glymur-lenovo-yoga-slim7x.dts"

        with tempfile.TemporaryDirectory() as tmpdir:
            td = Path(tmpdir)
            base_dts = td / "mahua-base.dts"
            base_pp = td / "mahua-base.pp"
            base_dtb = td / "mahua-base.dtb"
            base_dts.write_text(mahua["adapt"](orig_dts.read_text()))

            sp.run(
                ["cpp-13", "-nostdinc", "-I", str(qcom), "-I", str(inc),
                 "-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(base_dts), "-o", str(base_pp)],
                env=env, check=True, capture_output=True, text=True,
            )
            sp.run(
                ["dtc", "-I", "dts", "-O", "dtb", "-@", "-b", "0", "-i", str(qcom),
                 "-o", str(base_dtb), str(base_pp)],
                env=env, check=True, capture_output=True, text=True,
            )

            for dtso in (self.WWAN_DTSO, self.PM_DTSO):
                with self.subTest(overlay=dtso.name):
                    ov_pp = td / f"{dtso.stem}.pp"
                    ov_dtbo = td / f"{dtso.stem}.dtbo"
                    merged = td / f"merged-{dtso.stem}.dtb"
                    sp.run(
                        ["cpp-13", "-nostdinc", "-I", str(qcom), "-I", str(inc),
                         "-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(dtso), "-o", str(ov_pp)],
                        env=env, check=True, capture_output=True, text=True,
                    )
                    sp.run(
                        ["dtc", "-I", "dts", "-O", "dtb", "-@", "-i", str(qcom),
                         "-o", str(ov_dtbo), str(ov_pp)],
                        env=env, check=True, capture_output=True, text=True,
                    )
                    sp.run(
                        ["fdtoverlay", "-i", str(base_dtb), "-o", str(merged), str(ov_dtbo)],
                        env=env, check=True, capture_output=True, text=True,
                    )

                    props = audit_v12["nodes"](merged.read_bytes())
                    audit_v12["audit"](props)

                    # No cluster-2 phantom PMICs
                    spmi0 = "/soc@0/arbiter@c400000/spmi@c426000"
                    for bad_pmic in ("pmic@3", "pmic@8", "pmic@9"):
                        self.assertNotIn(f"{spmi0}/{bad_pmic}", props)

                    # Thermal critical trips <= 115000 mC and sane regulator bounds
                    crit_count = 0
                    for path, node in props.items():
                        if "/thermal-zones/" in path and (
                            path.endswith("/trips/trip-point-crit") or node.get("type") == b"critical\0"
                        ):
                            if "temperature" in node and len(node["temperature"]) == 4:
                                temp_mc = struct.unpack(">I", node["temperature"])[0]
                                crit_count += 1
                                self.assertLessEqual(temp_mc, 115000, path)
                                self.assertGreaterEqual(temp_mc, 75000, path)
                        if "regulator-min-microvolt" in node and "regulator-max-microvolt" in node:
                            lo = struct.unpack(">I", node["regulator-min-microvolt"])[0]
                            hi = struct.unpack(">I", node["regulator-max-microvolt"])[0]
                            self.assertLessEqual(lo, hi, path)
                            self.assertLessEqual(hi, 5500000, path)
                    self.assertGreater(crit_count, 0)

                    # Both overlays cleanly disable WWAN
                    for wwan_node in ("/soc@0/pcie@1c00000", "/soc@0/phy@1c06000", "/regulator-wwan"):
                        self.assertEqual(props[wwan_node]["status"], b"disabled\0", wwan_node)

                    if dtso == self.PM_DTSO:
                        for usb_node in ("/soc@0/usb@a000000", "/soc@0/usb@a600000", "/soc@0/usb@a800000"):
                            self.assertIn("snps,resume-hs-terminations", props[usb_node])
                        ldos = (
                            "/soc@0/rsc@18900000/regulators-0/ldo7",
                            "/soc@0/rsc@18900000/regulators-1/ldo1",
                            "/soc@0/rsc@18900000/regulators-1/ldo4",
                            "/soc@0/rsc@18900000/regulators-2/ldo2",
                            "/soc@0/rsc@18900000/regulators-2/ldo3",
                            "/soc@0/rsc@18900000/regulators-3/ldo1",
                            "/soc@0/rsc@18900000/regulators-3/ldo2",
                            "/soc@0/rsc@18900000/regulators-3/ldo4",
                            "/soc@0/rsc@18900000/regulators-4/ldo1",
                            "/soc@0/rsc@18900000/regulators-4/ldo2",
                            "/soc@0/rsc@18900000/regulators-4/ldo4",
                        )
                        for ldo in ldos:
                            self.assertIn("regulator-allow-set-load", props[ldo], ldo)
                            raw_modes = props[ldo]["regulator-allowed-modes"]
                            modes = [
                                struct.unpack(">I", raw_modes[i:i + 4])[0]
                                for i in range(0, len(raw_modes), 4)
                            ]
                            self.assertEqual(modes, [1, 3], ldo)


if __name__ == "__main__":
    unittest.main()
