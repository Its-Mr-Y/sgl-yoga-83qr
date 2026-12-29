"""Tests for Yoga 83QR RTC, lid/privacy GPIO, LED, I2C HID overlay, and host input files."""
from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
SWARM_TOOLS = ROOT.parents[1] / "tools/root"
UPSTREAM_V74 = ROOT.parents[1] / "upstream-ref/v7.4"

BASE_BOARD_DTS = ROOT / "hardware/glymur-lenovo-yoga-slim7x.dts"
BASE_BOARD_SHA = "daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c"
OVERLAY_DTSO = ROOT / "hardware/overlays/yoga-83qr-rtc-input.dtso"
CHECK_DT_SCRIPT = ROOT / "scripts/check-input-rtc-dt.py"
MAHUA_SCRIPT = ROOT / "scripts/mahua.py"
KERNEL_FRAG = ROOT / "kernel/rtc-input.txt"
KAS_PROFILE = ROOT / "kas/yoga-83qr-input.yml"
RECIPE_PATH = ROOT / "meta-sgl-lenovo-glymur/recipes-core/sgl-input/sgl-input-config_1.0.bb"
HOST_INPUT = ROOT / "host/input"

CHECK_DT = runpy.run_path(str(CHECK_DT_SCRIPT))


def _tool_env() -> dict[str, str]:
    env = os.environ.copy()
    if SWARM_TOOLS.is_dir():
        env["PATH"] = f"{SWARM_TOOLS}/usr/bin:{SWARM_TOOLS}/bin:{env.get('PATH', '')}"
        ld = env.get("LD_LIBRARY_PATH", "")
        extra_ld = f"{SWARM_TOOLS}/usr/lib/x86_64-linux-gnu:{SWARM_TOOLS}/usr/lib"
        env["LD_LIBRARY_PATH"] = f"{extra_ld}:{ld}" if ld else extra_ld
    return env


def _has_dt_toolchain() -> bool:
    env_path = _tool_env()["PATH"]
    return UPSTREAM_V74.is_dir() and all(
        shutil.which(tool, path=env_path) for tool in ("cpp-13", "dtc", "fdtoverlay")
    )


def _u32_pack(*vals: int) -> bytes:
    return struct.pack(f">{len(vals)}I", *vals)


def _minimal_valid_props() -> dict[str, dict[str, bytes]]:
    """Build a minimal in-memory Mahua DTB property tree that satisfies audit()."""
    tlmm = "/soc@0/pinctrl@f100000"
    i2c0 = CHECK_DT["I2C0"]
    i2c8 = CHECK_DT["I2C8"]
    rtc = CHECK_DT["PMK8850_RTC"]
    sdam2 = CHECK_DT["PMK8850_SDAM2"]

    tlmm_ph = 10
    ph_hall = 11
    ph_cam_priv = 12
    ph_cam_led = 13
    ph_tpad = 14
    ph_kybd = 15
    ph_ts0 = 16

    props: dict[str, dict[str, bytes]] = {
        "/": {
            "compatible": b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0",
        },
        tlmm: {
            "compatible": b"qcom,mahua-tlmm\0",
            "gpio-controller": b"",
            "phandle": _u32_pack(tlmm_ph),
            "gpio-reserved-ranges": _u32_pack(4, 4, 10, 2, 44, 4, 65, 1),
        },
        f"{tlmm}/hall-int-n-state": {
            "phandle": _u32_pack(ph_hall),
            "pins": b"gpio92\0",
            "function": b"gpio\0",
        },
        f"{tlmm}/cam-privacy-default-state": {
            "phandle": _u32_pack(ph_cam_priv),
            "pins": b"gpio99\0",
            "function": b"gpio\0",
            "bias-pull-up": b"",
        },
        f"{tlmm}/cam-indicator-en-state": {
            "phandle": _u32_pack(ph_cam_led),
            "pins": b"gpio111\0",
            "function": b"gpio\0",
        },
        f"{tlmm}/tpad-default-state": {
            "phandle": _u32_pack(ph_tpad),
            "pins": b"gpio3\0",
            "function": b"gpio\0",
        },
        f"{tlmm}/kybd-default-state": {
            "phandle": _u32_pack(ph_kybd),
            "pins": b"gpio67\0",
            "function": b"gpio\0",
        },
        f"{tlmm}/ts0-default-state": {
            "phandle": _u32_pack(ph_ts0),
        },
        f"{tlmm}/ts0-default-state/int-n-pins": {
            "pins": b"gpio51\0",
            "function": b"gpio\0",
        },
        f"{tlmm}/ts0-default-state/reset-n-pins": {
            "pins": b"gpio48\0",
            "function": b"gpio\0",
        },
        "/gpio-keys": {
            "compatible": b"gpio-keys\0",
            "pinctrl-0": _u32_pack(ph_hall, ph_cam_priv),
        },
        "/gpio-keys/switch-lid": {
            "gpios": _u32_pack(tlmm_ph, 92, 1),
            "linux,input-type": _u32_pack(5),
            "linux,code": _u32_pack(0),
            "wakeup-source": b"",
            "wakeup-event-action": _u32_pack(2),
            "debounce-interval": _u32_pack(15),
        },
        "/gpio-keys/switch-camera-privacy": {
            "gpios": _u32_pack(tlmm_ph, 99, 1),
            "linux,input-type": _u32_pack(5),
            "linux,code": _u32_pack(9),
            "debounce-interval": _u32_pack(15),
        },
        "/leds": {
            "compatible": b"gpio-leds\0",
            "pinctrl-0": _u32_pack(ph_cam_led),
        },
        "/leds/privacy-led": {
            "gpios": _u32_pack(tlmm_ph, 111, 0),
            "function": b"indicator\0",
            "color": _u32_pack(0),
            "default-state": b"off\0",
            "panic-indicator": b"",
        },
        i2c0: {
            "compatible": b"qcom,geni-i2c\0",
            "clock-frequency": _u32_pack(400000),
            "status": b"okay\0",
        },
        f"{i2c0}/touchpad@2c": {
            "compatible": b"hid-over-i2c\0",
            "reg": _u32_pack(0x2C),
            "hid-descr-addr": _u32_pack(0x20),
            "interrupts-extended": _u32_pack(tlmm_ph, 3, 8),
            "vdd-supply": _u32_pack(1),
            "vddl-supply": _u32_pack(2),
            "pinctrl-0": _u32_pack(ph_tpad),
            "wakeup-source": b"",
        },
        f"{i2c0}/keyboard@3a": {
            "compatible": b"hid-over-i2c\0",
            "reg": _u32_pack(0x3A),
            "hid-descr-addr": _u32_pack(0x1),
            "interrupts-extended": _u32_pack(tlmm_ph, 67, 8),
            "vdd-supply": _u32_pack(1),
            "vddl-supply": _u32_pack(2),
            "pinctrl-0": _u32_pack(ph_kybd),
            "wakeup-source": b"",
        },
        i2c8: {
            "compatible": b"qcom,geni-i2c\0",
            "clock-frequency": _u32_pack(400000),
            "status": b"okay\0",
        },
        f"{i2c8}/touchscreen@14": {
            "compatible": b"hid-over-i2c\0",
            "reg": _u32_pack(0x14),
            "hid-descr-addr": _u32_pack(0x1),
            "interrupts-extended": _u32_pack(tlmm_ph, 51, 8),
            "vdd-supply": _u32_pack(1),
            "vddl-supply": _u32_pack(2),
            "pinctrl-0": _u32_pack(ph_ts0),
            "post-power-on-delay-ms": _u32_pack(200),
        },
        rtc: {
            "compatible": b"qcom,pmk8350-rtc\0",
            "reg": _u32_pack(0x6100, 0x6200),
            "reg-names": b"rtc\0alarm\0",
            "qcom,no-alarm": b"",
        },
        sdam2: {
            "compatible": b"qcom,spmi-sdam\0",
        },
        f"{sdam2}/reboot-reason@48": {
            "reg": _u32_pack(0x48, 0x1),
            "bits": _u32_pack(1, 7),
        },
    }

    cpu_ph = 100
    for cluster in range(2):
        for core in range(6):
            mpidr = (cluster << 16) | (core << 8)
            props[f"/cpus/cpu@{mpidr:x}"] = {
                "phandle": _u32_pack(cpu_ph),
                "reg": _u32_pack(mpidr),
            }
            props[f"/cpus/cpu-map/cluster{cluster}/core{core}"] = {
                "cpu": _u32_pack(cpu_ph),
            }
            cpu_ph += 1

    return props


class RtcInputDeviceTreeTests(unittest.TestCase):
    def test_base_dts_unmodified_and_overlay_header(self):
        self.assertEqual(sha256(BASE_BOARD_DTS.read_bytes()).hexdigest(), BASE_BOARD_SHA)
        overlay_text = OVERLAY_DTSO.read_text()
        self.assertIn("/dts-v1/;", overlay_text)
        self.assertIn("/plugin/;", overlay_text)
        for forbidden in ("allow-set-time;", "qcom,uefi-rtc-info;", "nvmem-cells ="):
            self.assertNotIn(forbidden, overlay_text)

    @unittest.skipUnless(_has_dt_toolchain(), "requires cpp-13, dtc, fdtoverlay, and upstream-ref/v7.4")
    def test_dtc_fdtoverlay_and_check_script(self):
        env = _tool_env()
        mahua = runpy.run_path(str(MAHUA_SCRIPT))
        qcom = UPSTREAM_V74 / "arch/arm64/boot/dts/qcom"
        inc = UPSTREAM_V74 / "include"

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            base_dts = tdir / "mahua-lenovo-yoga-slim7x.dts"
            base_dts.write_text(mahua["adapt"](BASE_BOARD_DTS.read_text()))
            base_pp = tdir / "base.pp"
            base_dtb = tdir / "base.dtb"
            ov_pp = tdir / "overlay.pp"
            ov_dtbo = tdir / "overlay.dtbo"
            merged_dtb = tdir / "merged.dtb"

            subprocess.run(
                ["cpp-13", "-nostdinc", "-I", str(tdir), "-I", str(qcom), "-I", str(inc),
                 "-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(base_dts), "-o", str(base_pp)],
                env=env, check=True, capture_output=True, text=True,
            )
            subprocess.run(
                ["dtc", "-I", "dts", "-O", "dtb", "-@", "-b", "0", "-i", str(qcom),
                 "-i", str(tdir), "-o", str(base_dtb), str(base_pp)],
                env=env, check=True, capture_output=True, text=True,
            )
            subprocess.run(
                ["cpp-13", "-nostdinc", "-I", str(OVERLAY_DTSO.parent), "-I", str(qcom), "-I", str(inc),
                 "-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(OVERLAY_DTSO), "-o", str(ov_pp)],
                env=env, check=True, capture_output=True, text=True,
            )
            subprocess.run(
                ["dtc", "-I", "dts", "-O", "dtb", "-@", "-i", str(qcom),
                 "-i", str(OVERLAY_DTSO.parent), "-o", str(ov_dtbo), str(ov_pp)],
                env=env, check=True, capture_output=True, text=True,
            )
            subprocess.run(
                ["fdtoverlay", "-i", str(base_dtb), "-o", str(merged_dtb), str(ov_dtbo)],
                env=env, check=True, capture_output=True, text=True,
            )

            props = CHECK_DT["nodes"](merged_dtb.read_bytes())
            CHECK_DT["audit"](props)

            cli = subprocess.run(
                ["python3", str(CHECK_DT_SCRIPT), str(merged_dtb)],
                env=env, check=True, capture_output=True, text=True,
            )
            self.assertIn("83QR Mahua input/RTC DTB checked", cli.stdout)

            u32 = CHECK_DT["u32"]
            u32_cells = CHECK_DT["u32_cells"]
            lid = props["/gpio-keys/switch-lid"]
            self.assertEqual(u32(lid["debounce-interval"], "debounce-interval"), 15)
            self.assertIn("wakeup-source", lid)
            self.assertEqual(u32(lid["wakeup-event-action"], "wakeup-event-action"), 2)

            cam = props["/gpio-keys/switch-camera-privacy"]
            self.assertEqual(u32(cam["debounce-interval"], "debounce-interval"), 15)
            self.assertNotIn("wakeup-source", cam)

            led = props["/leds/privacy-led"]
            self.assertEqual(led["default-state"], b"off\0")
            self.assertIn("panic-indicator", led)

            self.assertIn("wakeup-source", props[f"{CHECK_DT['I2C0']}/touchpad@2c"])
            self.assertIn("wakeup-source", props[f"{CHECK_DT['I2C0']}/keyboard@3a"])
            ts = props[f"{CHECK_DT['I2C8']}/touchscreen@14"]
            self.assertEqual(u32(ts["post-power-on-delay-ms"], "post-power-on-delay-ms"), 200)
            self.assertNotIn("wakeup-source", ts)

            rtc = props[CHECK_DT["PMK8850_RTC"]]
            self.assertIn("qcom,no-alarm", rtc)
            for forbidden in ("allow-set-time", "qcom,uefi-rtc-info", "nvmem-cells", "nvmem-cell-names"):
                self.assertNotIn(forbidden, rtc)

            reboot = props[f"{CHECK_DT['PMK8850_SDAM2']}/reboot-reason@48"]
            self.assertEqual(u32_cells(reboot["reg"], "reg"), (0x48, 0x1))
            self.assertEqual(u32_cells(reboot["bits"], "bits"), (1, 7))
            self.assertEqual(
                u32_cells(props[CHECK_DT["TLMM"]]["gpio-reserved-ranges"], "gpio-reserved-ranges"),
                (4, 4, 10, 2, 44, 4, 65, 1),
            )

    def test_check_input_rtc_dt_rejects_mutations(self):
        base = _minimal_valid_props()
        CHECK_DT["audit"](base)

        def mutate_and_fail(name, fn):
            with self.subTest(case=name), self.assertRaises(ValueError):
                copy = deepcopy(base)
                fn(copy)
                CHECK_DT["audit"](copy)

        mutate_and_fail(
            "drop_gpio65_reservation",
            lambda p: p[CHECK_DT["TLMM"]].__setitem__("gpio-reserved-ranges", _u32_pack(4, 4, 10, 2, 44, 4, 65, 0)),
        )
        mutate_and_fail(
            "claim_gpio65_gpios",
            lambda p: p["/gpio-keys/switch-lid"].__setitem__("reset-gpios", _u32_pack(10, 65, 0)),
        )
        mutate_and_fail(
            "claim_gpio65_singular_gpio",
            lambda p: p["/gpio-keys/switch-lid"].__setitem__("enable-gpio", _u32_pack(10, 65, 0)),
        )
        mutate_and_fail(
            "claim_gpio65_pinctrl",
            lambda p: (
                p.__setitem__(f"{CHECK_DT['TLMM']}/bad-state", {"phandle": _u32_pack(99), "pins": b"gpio65\0"}),
                p["/leds"].__setitem__("pinctrl-0", _u32_pack(13, 99)),
            ),
        )
        mutate_and_fail(
            "i2c0_5b_bound",
            lambda p: p.__setitem__(f"{CHECK_DT['I2C0']}/something@5b", {"reg": _u32_pack(0x5B)}),
        )
        mutate_and_fail(
            "missing_lid_debounce",
            lambda p: p["/gpio-keys/switch-lid"].pop("debounce-interval"),
        )
        mutate_and_fail(
            "missing_privacy_debounce",
            lambda p: p["/gpio-keys/switch-camera-privacy"].pop("debounce-interval"),
        )
        for prop in ("allow-set-time", "qcom,uefi-rtc-info", "nvmem-cells", "nvmem-cell-names"):
            mutate_and_fail(
                f"rtc_{prop}",
                lambda p, k=prop: p[CHECK_DT["PMK8850_RTC"]].__setitem__(k, b""),
            )
        mutate_and_fail(
            "rtc_missing_no_alarm",
            lambda p: p[CHECK_DT["PMK8850_RTC"]].pop("qcom,no-alarm"),
        )
        mutate_and_fail(
            "privacy_switch_wakeup",
            lambda p: p["/gpio-keys/switch-camera-privacy"].__setitem__("wakeup-source", b""),
        )
        mutate_and_fail(
            "touchscreen_wakeup",
            lambda p: p[f"{CHECK_DT['I2C8']}/touchscreen@14"].__setitem__("wakeup-source", b""),
        )
        mutate_and_fail(
            "lid_wrong_wake_action",
            lambda p: p["/gpio-keys/switch-lid"].__setitem__("wakeup-event-action", _u32_pack(1)),
        )
        mutate_and_fail(
            "touchpad_disabled",
            lambda p: p[f"{CHECK_DT['I2C0']}/touchpad@2c"].__setitem__("status", b"disabled\0"),
        )


class KernelAndRecipeTests(unittest.TestCase):
    def test_kernel_fragment_and_kas_profile(self):
        lines = [
            ln.strip() for ln in KERNEL_FRAG.read_text().splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        ]
        for line in lines:
            self.assertNotIn("=", line)
            self.assertFalse(line.startswith("CONFIG_"))
        for required in (
            "RTC_CLASS", "RTC_DRV_PM8XXX", "NVMEM_SPMI_SDAM", "RTC_HCTOSYS",
            "NEW_LEDS", "LEDS_CLASS", "LEDS_GPIO", "LEDS_TRIGGERS",
            "KEYBOARD_GPIO", "INPUT_EVDEV", "I2C_HID_OF", "HID_MULTITOUCH", "I2C_CHARDEV",
        ):
            self.assertIn(required, lines)
        for forbidden in ("MODULES", "EFIVAR_FS"):
            self.assertNotIn(forbidden, lines)

        profile = yaml.safe_load(KAS_PROFILE.read_text())
        self.assertIn("kas/yoga-83qr-desktop.yml", profile["header"]["includes"])
        yoga_input = profile["local_conf_header"]["yoga_input"]
        for image in ("sgl-yoga-disk", "sgl-yoga-desktop", "sgl-yoga-wifi", "sgl-yoga-luks-desktop"):
            self.assertIn(f"IMAGE_INSTALL:append:pn-{image}", yoga_input)
            self.assertIn("sgl-input-config", yoga_input)

    def test_recipe_installs_expected_files_and_safe_probe(self):
        recipe = RECIPE_PATH.read_text()
        self.assertIn('COMPATIBLE_MACHINE = "^yoga-83qr$"', recipe)
        for installed in (
            "90-sgl-yoga.conf",
            "90-sgl-input.rules",
            "90-sgl-input.conf",
            "local-overrides.quirks",
            "sgl-input-probe",
            "README.md",
        ):
            self.assertIn(installed, recipe)

        match = re.search(r"cat <<'EOF' > \$\{D\}\$\{sbindir\}/sgl-input-probe\n(.*?)\nEOF", recipe, re.S)
        self.assertIsNotNone(match)
        probe_src = match.group(1)
        self.assertNotIn("i2cset", probe_src)
        self.assertNotIn("i2ctransfer", probe_src)
        self.assertIn("i2cdetect -y -r 0", probe_src)
        if os.name == "posix":
            subprocess.run(["sh", "-n"], input=probe_src, text=True, check=True, capture_output=True)


class HostInputConfigAndScriptTests(unittest.TestCase):
    def test_host_configs(self):
        tpad = (HOST_INPUT / "30-sgl-yoga-touchpad.conf").read_text()
        self.assertIn('MatchIsTouchpad "on"', tpad)
        self.assertIn('Driver "libinput"', tpad)
        self.assertIn('Option "ClickMethod" "clickfinger"', tpad)
        self.assertIn('Option "DisableWhileTyping" "true"', tpad)

        lid = (HOST_INPUT / "50-sgl-lid-sleep.conf").read_text()
        self.assertIn("[Login]", lid)
        self.assertIn("HandleLidSwitch=suspend", lid)
        self.assertIn("HandleLidSwitchExternalPower=suspend", lid)
        self.assertIn("HandleLidSwitchDocked=ignore", lid)
        self.assertIn("HoldoffTimeoutSec=30s", lid)

    def test_i2c0_probe_readonly_safety_and_sysfs(self):
        probe_path = HOST_INPUT / "sgl-i2c0-probe-readonly"
        src = probe_path.read_text()
        non_comment = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("#"))
        self.assertNotIn("i2cset", non_comment)
        self.assertNotIn("i2ctransfer", non_comment)
        self.assertNotRegex(non_comment, r"i2cdetect[^\n]*\s-q\b")

        if os.name != "posix":
            return
        subprocess.run(["bash", "-n", str(probe_path)], check=True, capture_output=True, text=True)
        subprocess.run(["bash", str(probe_path), "--help"], check=True, capture_output=True, text=True)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sysfs = root / "sys"
            dt = root / "dt"
            i2c_devs = sysfs / "bus/i2c/devices"
            i2c_devs.mkdir(parents=True)

            dt_i2c0 = dt / "soc@0/geniqup@bc0000/i2c@b80000"
            (dt_i2c0 / "touchpad@2c").mkdir(parents=True)
            (dt_i2c0 / "touchpad@2c/compatible").write_bytes(b"hid-over-i2c\0")

            adapter = i2c_devs / "i2c-4"
            adapter.mkdir()
            (adapter / "name").write_text("Geni-I2C\n")
            (adapter / "of_node").symlink_to(dt_i2c0)

            tpad = i2c_devs / "4-002c"
            tpad.mkdir()
            (tpad / "name").write_text("002c\n")
            (tpad / "modalias").write_text("of:NtouchpadT(null)Chid-over-i2c\n")

            (sysfs / "class/rtc/rtc0").mkdir(parents=True)
            (sysfs / "class/rtc/rtc0/name").write_text("pmk8350-rtc\n")
            (sysfs / "bus/nvmem/devices/pmk8850_sdam_2").mkdir(parents=True)
            (sysfs / "bus/nvmem/devices/pmk8850_sdam_2/type").write_text("NVMEM\n")

            res = subprocess.run(
                ["bash", str(probe_path), "--sysfs-root", str(sysfs), "--dt-root", str(dt)],
                check=True, capture_output=True, text=True,
            )
            self.assertIn("Adapter: i2c-4", res.stdout)
            self.assertIn("device 4-002c", res.stdout)
            self.assertIn("0x5b: no DT child node defined", res.stdout)
            self.assertIn("rtc0: name='pmk8350-rtc'", res.stdout)

            # Verify --receive-byte refuses if 0x5b already has a bound driver.
            dev_5b = i2c_devs / "4-005b"
            dev_5b.mkdir()
            dummy_drv = root / "dummy_drv"
            dummy_drv.mkdir()
            (dev_5b / "driver").symlink_to(dummy_drv)
            refused = subprocess.run(
                ["bash", str(probe_path), "--sysfs-root", str(sysfs), "--dt-root", str(dt),
                 "--bus", "i2c-4", "--receive-byte"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("already bound to driver dummy_drv", refused.stderr)

            # Verify invalid --bus / SGL_I2C0_BUS values fail fast with exit code 2.
            for bad_bus in ("bad", "-1", "0;id", ""):
                bad_res = subprocess.run(
                    ["bash", str(probe_path), "--sysfs-root", str(sysfs), "--dt-root", str(dt),
                     "--bus", bad_bus],
                    capture_output=True, text=True,
                )
                self.assertEqual(bad_res.returncode, 2, f"expected rc=2 for --bus {bad_bus!r}")
                self.assertIn("Invalid I2C bus", bad_res.stderr)

            # Verify multiple *@5b DT nodes do not trigger `[ ! -e ... ]` word-splitting error.
            (dt_i2c0 / "foo@5b").mkdir()
            (dt_i2c0 / "bar@5b").mkdir()
            multi_res = subprocess.run(
                ["bash", str(probe_path), "--sysfs-root", str(sysfs), "--dt-root", str(dt)],
                check=True, capture_output=True, text=True,
            )
            self.assertIn("child: foo@5b", multi_res.stdout)
            self.assertIn("child: bar@5b", multi_res.stdout)
            self.assertNotIn("no DT child node defined", multi_res.stdout)

    @unittest.skipUnless(os.name == "posix", "requires POSIX shell")
    def test_privacy_watch_syntax_and_event_stream(self):
        watch_path = HOST_INPUT / "sgl-privacy-watch"
        subprocess.run(["bash", "-n", str(watch_path)], check=True, capture_output=True, text=True)
        subprocess.run(["bash", str(watch_path), "--help"], check=True, capture_output=True, text=True)

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            stream = tdir / "evdev.bin"
            # Two 64-bit struct input_event records: EV_SW (5), SW_CAMERA_LENS_COVER (9), 1 then 0.
            stream.write_bytes(
                struct.pack("<QQHHi", 0, 0, 5, 9, 1)
                + struct.pack("<QQHHi", 0, 0, 5, 9, 0)
            )
            # Also exercise a bare relative --status-file (no directory component).
            res = subprocess.run(
                ["bash", str(watch_path), "--device", str(stream),
                 "--status-file", "camera.status", "--no-notify"],
                cwd=str(tdir), check=True, capture_output=True, text=True,
            )
            self.assertIn("Camera privacy: covered (SW_CAMERA_LENS_COVER)", res.stdout)
            self.assertIn("Camera privacy: uncovered (SW_CAMERA_LENS_COVER)", res.stdout)
            self.assertEqual((tdir / "camera.status").read_text().strip(), "uncovered")

    @unittest.skipUnless(os.name == "posix", "requires POSIX shell and PTY")
    def test_privacy_watch_python_fallback_and_sysfs_discovery(self):
        watch_path = HOST_INPUT / "sgl-privacy-watch"
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            fake_bin = tdir / "bin"
            fake_bin.mkdir()
            for cmd in ("cat", "chmod", "dd", "id", "mkdir", "mktemp", "mv", "od", "rm"):
                real = shutil.which(cmd)
                if real:
                    (fake_bin / cmd).symlink_to(real)

            fake_py = fake_bin / "python3"
            fake_py.write_text("#!/bin/sh\ncat >/dev/null\nexit \"${MOCK_PY_RC:-0}\"\n")
            fake_py.chmod(0o755)

            master_fd, slave_fd = os.openpty()
            try:
                slave_name = os.ttyname(slave_fd)
                base_env = {"PATH": str(fake_bin), "HOME": str(tdir), "XDG_RUNTIME_DIR": str(tdir)}

                # Regression check: rc=0 from python3 EVIOCGSW fallback must print 'uncovered', not 'covered'.
                uncovered = subprocess.run(
                    ["/bin/bash", str(watch_path), "--device", slave_name, "--status"],
                    env={**base_env, "MOCK_PY_RC": "0"},
                    check=True, capture_output=True, text=True,
                )
                self.assertEqual(uncovered.stdout.strip(), "uncovered")

                covered = subprocess.run(
                    ["/bin/bash", str(watch_path), "--device", slave_name, "--status"],
                    env={**base_env, "MOCK_PY_RC": "10"},
                    check=True, capture_output=True, text=True,
                )
                self.assertEqual(covered.stdout.strip(), "covered")
            finally:
                os.close(slave_fd)
                os.close(master_fd)

            # Verify sysfs discovery prefers gpio-keys and --status falls back cleanly.
            sysfs_in = tdir / "sys_input"
            for ev, name, sw in (("event0", "other-dev", "200"), ("event3", "gpio-keys", "0 201")):
                caps = sysfs_in / ev / "device/capabilities"
                caps.mkdir(parents=True)
                (sysfs_in / ev / "device/name").write_text(f"{name}\n")
                (caps / "sw").write_text(f"{sw}\n")

            status_file = tdir / "cached.status"
            status_file.write_text("covered\n")
            missing_dev = subprocess.run(
                ["bash", str(watch_path), "--status", "--status-file", str(status_file)],
                env={**os.environ, "SGL_PRIVACY_SYSFS_INPUT": str(sysfs_in)},
                capture_output=True, text=True,
            )
            # Discovered /dev/input/event3 isn't readable in test sandbox; fails cleanly with path in stderr.
            self.assertNotEqual(missing_dev.returncode, 0)
            self.assertIn("/dev/input/event3", missing_dev.stderr)

            empty_sysfs = tdir / "empty_input"
            empty_sysfs.mkdir()
            fallback = subprocess.run(
                ["bash", str(watch_path), "--status", "--status-file", str(status_file)],
                env={**os.environ, "SGL_PRIVACY_SYSFS_INPUT": str(empty_sysfs)},
                check=True, capture_output=True, text=True,
            )
            self.assertEqual(fallback.stdout.strip(), "covered")

    def test_docs_probe_0x5b_matches_script(self):
        doc_text = (ROOT / "docs/RTC-LID-INPUT.md").read_text()
        self.assertNotIn("16-byte register snapshot", doc_text)
        self.assertIn("sgl-input-probe --probe-0x5b", doc_text)


if __name__ == "__main__":
    unittest.main()
