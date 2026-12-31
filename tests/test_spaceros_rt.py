"""Static, syntax, synthetic-fixture, and DT overlay tests for Space ROS RT."""
import json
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

try:
    import yaml
except ImportError:  # pragma: no cover - optional on minimal Windows Python
    yaml = None

ROOT = Path(__file__).resolve().parents[1]
KAS_DIR = ROOT / "kas"
META_SGL = ROOT / "meta-sgl-lenovo-glymur"
HOST_RT = ROOT / "host" / "rt"
OVERLAY = ROOT / "hardware" / "overlays" / "yoga-83qr-spaceros-rt.dtso"
BASE_DTS = ROOT / "hardware" / "glymur-lenovo-yoga-slim7x.dts"
BASE_DTS_SHA256 = "daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c"
SWARM_TOOLS_BIN = Path.home() / "sgl-swarm" / "tools" / "root" / "usr" / "bin"
UPSTREAM_V74 = Path.home() / "sgl-swarm" / "upstream-ref" / "v7.4"


def _tool_path(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    candidate = SWARM_TOOLS_BIN / name
    if candidate.is_file():
        return str(candidate)
    return None


def _tool_env() -> dict[str, str]:
    env = os.environ.copy()
    root = Path.home() / "sgl-swarm" / "tools" / "root"
    if root.is_dir():
        env["PATH"] = f"{root}/usr/bin:{root}/bin:{env.get('PATH', '')}"
        ld = env.get("LD_LIBRARY_PATH", "")
        extra_ld = f"{root}/usr/lib/x86_64-linux-gnu:{root}/usr/lib"
        env["LD_LIBRARY_PATH"] = f"{extra_ld}:{ld}" if ld else extra_ld
    return env


def _parse_cfg_assignments(text: str) -> tuple[dict[str, str], set[str]]:
    enabled: dict[str, str] = {}
    disabled: set[str] = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m_dis = re.match(r"^#\s*(CONFIG_[A-Z0-9_]+)\s+is not set$", line)
        if m_dis:
            disabled.add(m_dis.group(1))
            continue
        if line.startswith("#"):
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            enabled[k.strip()] = v.strip()
    return enabled, disabled


def _make_cpulist_helpers(root: Path) -> None:
    cpu = root / "sys/devices/system/cpu"
    cpu.mkdir(parents=True, exist_ok=True)
    (cpu / "possible").write_text("0-11\n", encoding="utf-8")
    (cpu / "online").write_text("0-11\n", encoding="utf-8")
    (cpu / "isolated").write_text("6-11\n", encoding="utf-8")
    (cpu / "nohz_full").write_text("6-11\n", encoding="utf-8")
    for idx in range(12):
        cdir = cpu / f"cpu{idx}" / "cpufreq"
        cdir.mkdir(parents=True, exist_ok=True)
        gov = "performance" if idx >= 6 else "schedutil"
        (cdir / "scaling_governor").write_text(gov + "\n", encoding="utf-8")


class TestKasProfiles(unittest.TestCase):
    @unittest.skipIf(yaml is None, "PyYAML is not installed")
    def test_hw_full_and_spaceros_rt_yaml(self):
        hw_full = yaml.safe_load((KAS_DIR / "yoga-83qr-hw-full.yml").read_text(encoding="utf-8"))
        rt = yaml.safe_load((KAS_DIR / "yoga-83qr-spaceros-rt.yml").read_text(encoding="utf-8"))

        self.assertEqual(hw_full["header"]["version"], 14)
        self.assertEqual(hw_full["header"]["includes"], ["kas/yoga-83qr-luks-desktop.yml"])
        self.assertEqual(hw_full["target"], ["sgl-yoga-hw-full"])
        hw_hdr = hw_full["local_conf_header"]["yoga_hw_full"]
        self.assertIn('SGL_WORKSTATION_PROFILE = "hw-full"', hw_hdr)
        self.assertIn('IMAGE_FSTYPES:pn-sgl-yoga-hw-full = "ext4 tar.gz"', hw_hdr)
        self.assertIn('DISTRO_FEATURES:append = " bluetooth alsa"', hw_hdr)
        self.assertIn('MACHINE_FEATURES:append = " bluetooth alsa rtc"', hw_hdr)

        self.assertEqual(rt["header"]["version"], 14)
        self.assertEqual(rt["header"]["includes"], ["kas/yoga-83qr-hw-full.yml"])
        self.assertEqual(rt["target"], ["sgl-yoga-spaceros-rt"])
        rt_hdr = rt["local_conf_header"]["yoga_spaceros_rt"]
        self.assertIn('SGL_WORKSTATION_PROFILE = "spaceros-rt"', rt_hdr)
        self.assertIn('SGL_HOUSEKEEPING_CPUS = "0-5"', rt_hdr)
        self.assertIn('SGL_REALTIME_CPUS = "6-11"', rt_hdr)
        self.assertIn('SGL_RT_DT_OVERLAY = "hardware/overlays/yoga-83qr-spaceros-rt.dtso"', rt_hdr)
        for flag in (
            "isolcpus=nohz,domain,managed_irq,6-11",
            "nohz_full=6-11",
            "rcu_nocbs=6-11",
            "irqaffinity=0-5",
            "preempt=full",
            "threadirqs",
        ):
            self.assertIn(flag, rt_hdr)

    @unittest.skipIf(yaml is None, "PyYAML is not installed")
    def test_local_kas_include_chain_and_security(self):
        seen: list[str] = []
        cur = "kas/yoga-83qr-spaceros-rt.yml"
        while cur:
            self.assertNotIn(cur, seen, f"Cycle in kas includes at {cur}")
            seen.append(cur)
            doc = yaml.safe_load((ROOT / cur).read_text(encoding="utf-8"))
            self.assertIsInstance(doc, dict)
            includes = doc.get("header", {}).get("includes", [])
            next_local = [inc for inc in includes if isinstance(inc, str)]
            self.assertLessEqual(len(next_local), 1)
            cur = next_local[0] if next_local else ""

        self.assertEqual(seen[-1], "kas/yoga-83qr.yml")
        base = yaml.safe_load((KAS_DIR / "yoga-83qr.yml").read_text(encoding="utf-8"))
        self.assertEqual(base["machine"], "yoga-83qr")
        self.assertEqual(base["distro"], "sgl")
        for inc in base["header"]["includes"]:
            self.assertNotIn("common.yml", inc.get("file", ""))


class TestRtKernelConfig(unittest.TestCase):
    def test_kernel_fragment_matches_manifest(self):
        manifest = [
            line.strip()
            for line in (ROOT / "kernel" / "spaceros-rt.txt").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        cfg_path = META_SGL / "recipes-kernel" / "linux" / "files" / "yoga-83qr-spaceros-rt.cfg"
        cfg_text = cfg_path.read_text(encoding="utf-8")
        self.assertNotIn("\r\n", cfg_text)

        enabled, disabled = _parse_cfg_assignments(cfg_text)
        self.assertNotIn("m", enabled.values(), "Monolithic policy forbids =m modules")
        for sym in (
            "CONFIG_MODULES",
            "CONFIG_PREEMPT_NONE",
            "CONFIG_PREEMPT_VOLUNTARY",
            "CONFIG_PREEMPT_RT",
            "CONFIG_HZ_PERIODIC",
            "CONFIG_NO_HZ_IDLE",
            "CONFIG_TICK_CPU_ACCOUNTING",
            "CONFIG_RCU_NOCB_CPU_DEFAULT_ALL",
            "CONFIG_RT_GROUP_SCHED",
        ):
            self.assertIn(sym, disabled)
            self.assertNotIn(sym, enabled)

        for sym in manifest:
            self.assertEqual(enabled.get(f"CONFIG_{sym}"), "y", f"Missing CONFIG_{sym}=y in {cfg_path}")


class TestYoctoRecipes(unittest.TestCase):
    def test_all_recipes_syntax_and_lf(self):
        bb_files = sorted(list(META_SGL.rglob("*.bb")) + list(META_SGL.rglob("*.bbappend")))
        self.assertGreater(len(bb_files), 0)

        for bb in bb_files:
            with self.subTest(recipe=str(bb.relative_to(ROOT))):
                raw = bb.read_bytes()
                self.assertNotIn(b"\r\n", raw, f"CRLF line endings in {bb}")
                text = raw.decode("utf-8")

                # Validate balanced curly braces across recipe functions and inline Python blocks.
                depth = 0
                for ch in text:
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        self.assertGreaterEqual(depth, 0, f"Unmatched '}}' in {bb}")
                self.assertEqual(depth, 0, f"Unclosed '{{' in {bb}")

                # Verify local SGL layer require targets exist in meta-sgl-lenovo-glymur.
                for req in re.findall(r"^\s*require\s+(\S+)", text, re.M):
                    if req.startswith("recipes-") and "/sgl-" in req:
                        self.assertTrue((META_SGL / req).is_file(), f"Missing required file {req} from {bb}")

                # Verify file:// SRC_URI items exist beside the recipe or via FILESEXTRAPATHS.
                extra_dirs = []
                for m_ep in re.findall(r'FILESEXTRAPATHS:prepend\s*:=\s*"([^"]+)"', text):
                    for part in m_ep.split(":"):
                        part = part.strip()
                        if part.startswith("${THISDIR}/"):
                            extra_dirs.append((bb.parent / part[len("${THISDIR}/"):]).resolve())
                        elif part.startswith("${THISDIR_ROOT}/"):
                            extra_dirs.append((ROOT / part[len("${THISDIR_ROOT}/"):]).resolve())
                for uri in re.findall(r"file://([^\s\"']+)", text):
                    if "${" in uri:
                        continue
                    candidates = [bb.parent / "files" / uri, bb.parent / uri, *(d / uri for d in extra_dirs)]
                    self.assertTrue(
                        any(c.exists() for c in candidates),
                        f"Missing SRC_URI file://{uri} for {bb}",
                    )

                # Syntax-check inline BitBake python hooks.
                for name, body in re.findall(r"python\s+(sgl_\w+)\(\)\s*\{\n(.*?)\n\}", text, re.S):
                    compile("def " + name + "():\n" + body, str(bb), "exec")

    def test_mission_check_and_system_check_recipes(self):
        mission_bb = META_SGL / "recipes-core" / "sgl-mission-check" / "sgl-mission-check_1.0.bb"
        sys_bb = META_SGL / "recipes-core" / "sgl-system-check" / "sgl-system-check_1.0.bb"
        self.assertTrue(sys_bb.is_file())
        self.assertTrue(mission_bb.is_file())

        m_text = mission_bb.read_text(encoding="utf-8")
        self.assertIn('COMPATIBLE_MACHINE = "^yoga-83qr$"', m_text)
        self.assertIn('SRC_URI = "file://sgl-mission-check"', m_text)
        self.assertIn("${D}${sbindir}/sgl-mission-check", m_text)
        self.assertIn('RDEPENDS:${PN} = "busybox"', m_text)

        # Keep VM-only sgl-system-check untouched.
        s_text = sys_bb.read_text(encoding="utf-8")
        self.assertIn("${D}${sbindir}/sgl-system-check", s_text)

        layer_conf = (META_SGL / "conf" / "layer.conf").read_text(encoding="utf-8")
        self.assertIn('LAYERSERIES_COMPAT_sglyoga = "scarthgap"', layer_conf)

    def test_workstation_image_recipes_and_hooks(self):
        hw_bb = META_SGL / "recipes-core" / "images" / "sgl-yoga-hw-full.bb"
        rt_bb = META_SGL / "recipes-core" / "images" / "sgl-yoga-spaceros-rt.bb"
        self.assertTrue(hw_bb.is_file())
        self.assertTrue(rt_bb.is_file())
        hw_text = hw_bb.read_text(encoding="utf-8")
        rt_text = rt_bb.read_text(encoding="utf-8")
        self.assertIn("require recipes-core/images/sgl-yoga-luks-desktop.bb", hw_text)
        self.assertIn("sgl-mission-check", hw_text)
        self.assertIn("bluez5", hw_text)
        self.assertIn("alsa-utils", hw_text)
        self.assertIn("require recipes-core/images/sgl-yoga-hw-full.bb", rt_text)
        self.assertIn("util-linux", rt_text)
        self.assertIn("python3-core", rt_text)

        hooks = runpy.run_path(str(ROOT / "tests" / "test_install_profiles.py"))
        from types import ModuleType, SimpleNamespace
        from unittest.mock import patch

        def run_recipe_hook(recipe_text: str, root: Path, distro_features: str) -> None:
            name, body = re.search(r"python (sgl_\w+)\(\) \{\n(.+?)\n\}", recipe_text, re.S).groups()
            props = {"IMAGE_ROOTFS": str(root), "DISTRO_FEATURES": distro_features}
            oe = ModuleType("oe")
            oe.path = ModuleType("oe.path")
            oe.path.realpath = lambda p, b: str(Path(p).resolve(strict=True))
            env = {
                "d": SimpleNamespace(getVar=props.get),
                "bb": SimpleNamespace(fatal=lambda msg: (_ for _ in ()).throw(ValueError(msg))),
            }
            with patch.dict(sys.modules, {"oe": oe, "oe.path": oe.path}):
                exec(compile("def " + name + "():\n" + body, name, "exec"), env)
                env[name]()

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for rel in (
                "usr/sbin/sgl-mission-check",
                "usr/bin/bluetoothctl",
                "usr/bin/aplay",
                "usr/bin/taskset",
                "usr/bin/chrt",
                "usr/bin/python3",
            ):
                hooks["fixture"](root, rel)

            if os.name == "posix":
                run_recipe_hook(hw_text, root, "x11 systemd pam bluetooth alsa")
                run_recipe_hook(rt_text, root, "x11 systemd pam bluetooth alsa")
                with self.assertRaisesRegex(ValueError, "Bluetooth and ALSA"):
                    run_recipe_hook(hw_text, root, "x11 systemd pam")
                with self.assertRaisesRegex(ValueError, "PAM"):
                    run_recipe_hook(rt_text, root, "x11 systemd bluetooth alsa")
                (root / "usr/sbin/sgl-mission-check").unlink()
                with self.assertRaises((FileNotFoundError, ValueError)):
                    run_recipe_hook(hw_text, root, "x11 systemd pam bluetooth alsa")


class TestShellScripts(unittest.TestCase):
    def test_unix_lf_and_no_forbidden_commands(self):
        scripts = [
            HOST_RT / "sgl-rt-partition",
            META_SGL / "recipes-core" / "sgl-mission-check" / "files" / "sgl-mission-check",
            META_SGL / "recipes-core" / "sgl-system-check" / "files" / "sgl-system-check",
        ]
        for path in scripts:
            with self.subTest(script=str(path.relative_to(ROOT))):
                raw = path.read_bytes()
                self.assertNotIn(b"\r\n", raw)
                self.assertTrue(raw.startswith(b"#!/bin/sh\n"))

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_shell_syntax_and_rt_partition_dry_run_and_fixture(self):
        rt_part = HOST_RT / "sgl-rt-partition"
        mission_chk = META_SGL / "recipes-core" / "sgl-mission-check" / "files" / "sgl-mission-check"

        subprocess.run(["sh", "-n", str(rt_part)], check=True)
        subprocess.run(["sh", "-n", str(mission_chk)], check=True)
        subprocess.run(["sh", str(rt_part), "--help"], check=True, stdout=subprocess.PIPE, text=True)
        subprocess.run(["sh", str(mission_chk), "--help"], check=True, stdout=subprocess.PIPE, text=True)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_cpulist_helpers(root)
            dt_compat = root / "sys/firmware/devicetree/base/compatible"
            dt_compat.parent.mkdir(parents=True, exist_ok=True)
            dt_compat.write_bytes(b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0")
            cmdline = root / "proc/cmdline"
            cmdline.parent.mkdir(parents=True, exist_ok=True)
            cmdline.write_text(
                "isolcpus=nohz,domain,managed_irq,6-11 nohz_full=6-11 rcu_nocbs=6-11 "
                "irqaffinity=0-5 preempt=full threadirqs\n",
                encoding="utf-8",
            )
            irq_dir = root / "proc/irq"
            irq_dir.mkdir(parents=True, exist_ok=True)
            (irq_dir / "default_smp_affinity").write_text("fff\n", encoding="utf-8")
            (irq_dir / "42").mkdir()
            (irq_dir / "42/smp_affinity_list").write_text("0-11\n", encoding="utf-8")
            (irq_dir / "43").mkdir()
            (irq_dir / "43/smp_affinity_list").write_text("0-5\n", encoding="utf-8")

            env = os.environ.copy()
            env.update({
                "SGL_RT_PROC_IRQ": str(irq_dir),
                "SGL_RT_PROC_CMDLINE": str(cmdline),
                "SGL_RT_SYS_CPU": str(root / "sys/devices/system/cpu"),
                "SGL_RT_DT_COMPAT": str(dt_compat),
            })

            st = subprocess.run(["sh", str(rt_part), "--status"], env=env, check=True, capture_output=True, text=True)
            self.assertIn("Cluster 1 (6-11) isolated in kernel sysfs", st.stdout)
            self.assertIn("total=2 hk_confined=1 outside_hk=1", st.stdout)

            dry = subprocess.run(
                ["sh", str(rt_part), "--dry-run", "--steer-irqs", "--governor", "performance", "--", "true"],
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn("[dry-run] write 03f ->", dry.stdout)
            self.assertIn("[dry-run] exec taskset -c 6-11 chrt -f 80 true", dry.stdout)
            self.assertEqual((irq_dir / "default_smp_affinity").read_text(encoding="utf-8").strip(), "fff")

            live = subprocess.run(
                ["sh", str(rt_part), "--steer-irqs", "--governor", "performance"],
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn("steered=1 already_ok=1 skipped_fixed=0", live.stdout)
            self.assertEqual((irq_dir / "default_smp_affinity").read_text(encoding="utf-8").strip(), "03f")
            self.assertEqual((irq_dir / "42/smp_affinity_list").read_text(encoding="utf-8").strip(), "0-5")

            overlap = subprocess.run(
                ["sh", str(rt_part), "--hk-cpus", "0-6", "--rt-cpus", "6-11", "--status"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(overlap.returncode, 0)
            self.assertIn("must not overlap", overlap.stderr)

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_mission_check_synthetic_pass_and_fail(self):
        mission_chk = META_SGL / "recipes-core" / "sgl-mission-check" / "files" / "sgl-mission-check"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _make_cpulist_helpers(root)
            sys_dir = root / "sys"
            proc_dir = root / "proc"
            dev_dir = root / "dev"
            run_dir = root / "run"
            dev_dir.mkdir(parents=True)
            (dev_dir / "mqueue").mkdir()
            (dev_dir / "watchdog0").write_text("")  # placeholder; check uses -c, warn ok if not char dev

            os_rel = root / "os-release"
            os_rel.write_text("ID=sgl\n", encoding="utf-8")

            # DT nodes
            dt = sys_dir / "firmware/devicetree/base"
            (dt / "cpus").mkdir(parents=True)
            (dt / "compatible").write_bytes(b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0")
            for idx in range(6):
                (dt / "cpus" / f"cpu@{idx * 0x100:x}").mkdir()
                (dt / "cpus" / f"cpu@{0x10000 + idx * 0x100:x}").mkdir()
            pinctrl = dt / "soc@0/pinctrl@f100000"
            pinctrl.mkdir(parents=True)
            (pinctrl / "gpio-reserved-ranges").write_bytes(struct.pack(">8I", 4, 4, 10, 2, 44, 4, 65, 1))
            (dt / "soc@0/watchdog@17600000").mkdir(parents=True)
            (dt / "soc@0/watchdog@17600000/status").write_bytes(b"okay\0")
            chosen = dt / "chosen"
            chosen.mkdir(parents=True)
            (chosen / "sgl,mission-profile").write_bytes(b"spaceros-rt\0")
            (chosen / "sgl,housekeeping-cpus").write_bytes(b"0-5\0")
            (chosen / "sgl,realtime-cpus").write_bytes(b"6-11\0")
            idle_states = dt / "cpus/domain-idle-states"
            (idle_states / "cluster-sleep-0").mkdir(parents=True)
            (idle_states / "domain-sleep-0").mkdir(parents=True)
            (idle_states / "cluster-sleep-0/status").write_bytes(b"disabled\0")
            (idle_states / "domain-sleep-0/status").write_bytes(b"disabled\0")

            dmi = sys_dir / "class/dmi/id"
            dmi.mkdir(parents=True)
            (dmi / "product_name").write_text("83QR\n", encoding="utf-8")

            # Clock & RTC
            clk = sys_dir / "devices/system/clocksource/clocksource0"
            clk.mkdir(parents=True)
            (clk / "current_clocksource").write_text("arch_sys_counter\n", encoding="utf-8")
            rtc = sys_dir / "class/rtc/rtc0"
            rtc.mkdir(parents=True)
            (rtc / "name").write_text("pm8xxx_rtc\n", encoding="utf-8")
            (rtc / "date").write_text("2026-12-28\n", encoding="utf-8")
            (rtc / "time").write_text("12:00:00\n", encoding="utf-8")
            (run_dir / "systemd/timesync").mkdir(parents=True)
            (run_dir / "systemd/timesync/synchronized").write_text("", encoding="utf-8")

            # LUKS2 dm-crypt root
            (proc_dir / "self").mkdir(parents=True)
            (proc_dir / "self/mountinfo").write_text(
                "20 1 254:0 / / rw,relatime shared:1 - ext4 /dev/mapper/sglroot rw\n",
                encoding="utf-8",
            )
            dm = sys_dir / "block/dm-0"
            (dm / "dm").mkdir(parents=True)
            (dm / "slaves/nvme0n1p3").mkdir(parents=True)
            (dm / "dev").write_text("254:0\n", encoding="utf-8")
            (dm / "ro").write_text("0\n", encoding="utf-8")
            (dm / "dm/name").write_text("sglroot\n", encoding="utf-8")
            (dm / "dm/uuid").write_text("CRYPT-LUKS2-0123456789abcdef-sglroot\n", encoding="utf-8")
            (dm / "dm/suspended").write_text("0\n", encoding="utf-8")
            (dm / "slaves/nvme0n1p3/uevent").write_text("PARTNAME=sgl-luks\n", encoding="utf-8")

            # Thermal zones <= 115000 mC
            tz = sys_dir / "class/thermal/thermal_zone0"
            tz.mkdir(parents=True)
            (tz / "type").write_text("cpu0-thermal\n", encoding="utf-8")
            (tz / "temp").write_text("52000\n", encoding="utf-8")
            (tz / "trip_point_0_type").write_text("critical\n", encoding="utf-8")
            (tz / "trip_point_0_temp").write_text("115000\n", encoding="utf-8")

            # Power supply
            ac = sys_dir / "class/power_supply/AC"
            bat = sys_dir / "class/power_supply/BAT0"
            ac.mkdir(parents=True)
            bat.mkdir(parents=True)
            (ac / "type").write_text("USB_PD\n", encoding="utf-8")
            (ac / "online").write_text("1\n", encoding="utf-8")
            (bat / "type").write_text("Battery\n", encoding="utf-8")
            (bat / "status").write_text("Charging\n", encoding="utf-8")
            (bat / "capacity").write_text("88\n", encoding="utf-8")

            # Watchdog
            wdt = sys_dir / "class/watchdog/watchdog0"
            wdt.mkdir(parents=True)
            (wdt / "identity").write_text("qcom-wdt\n", encoding="utf-8")
            (wdt / "state").write_text("active\n", encoding="utf-8")
            (wdt / "timeout").write_text("30\n", encoding="utf-8")
            (wdt / "timeleft").write_text("29\n", encoding="utf-8")
            (wdt / "bootstatus").write_text("0\n", encoding="utf-8")

            # RT cmdline, IRQs, mqueue
            (proc_dir / "cmdline").write_text(
                "isolcpus=nohz,domain,managed_irq,6-11 nohz_full=6-11 rcu_nocbs=6-11 "
                "irqaffinity=0-5 preempt=full threadirqs\n",
                encoding="utf-8",
            )
            (proc_dir / "irq/10").mkdir(parents=True)
            (proc_dir / "irq/default_smp_affinity").write_text("03f\n", encoding="utf-8")
            (proc_dir / "irq/10/smp_affinity_list").write_text("0-5\n", encoding="utf-8")
            (proc_dir / "sys/fs/mqueue").mkdir(parents=True)
            (proc_dir / "sys/fs/mqueue/msg_max").write_text("10\n", encoding="utf-8")

            env = os.environ.copy()
            env.update({
                "SGL_MISSION_SYS": str(sys_dir),
                "SGL_MISSION_PROC": str(proc_dir),
                "SGL_MISSION_DEV": str(dev_dir),
                "SGL_MISSION_RUN": str(run_dir),
                "SGL_MISSION_OS_RELEASE": str(os_rel),
                "SGL_MISSION_ARCH": "aarch64",
                "SGL_MISSION_EPOCH": "1767000000",
                "SGL_MISSION_SKIP_HOST_CMDS": "1",
            })

            res = subprocess.run(
                ["sh", str(mission_chk), "--profile", "spaceros-rt", "--strict", "--json"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            report = json.loads(res.stdout)
            self.assertEqual(report["overall"], "PASS")
            self.assertEqual(report["counts"], {"pass": 7, "warn": 0, "fail": 0})

            # Exceeding 115000 mC critical ceiling must fail.
            (tz / "trip_point_0_temp").write_text("121000\n", encoding="utf-8")
            bad = subprocess.run(
                ["sh", str(mission_chk), "--profile", "spaceros-rt", "--json"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(bad.returncode, 1)
            bad_report = json.loads(bad.stdout)
            self.assertEqual(bad_report["overall"], "FAIL")
            thermal = [c for c in bad_report["checks"] if c["name"] == "thermal-margins"][0]
            self.assertEqual(thermal["status"], "FAIL")

            # Restore thermal limit and verify mountinfo without optional fields
            # (plus an earlier initramfs rootfs line) still resolves LUKS2 root.
            (tz / "trip_point_0_temp").write_text("115000\n", encoding="utf-8")
            (proc_dir / "self/mountinfo").write_text(
                "1 1 0:2 / / rw - rootfs rootfs rw\n"
                "20 1 254:0 / / rw,relatime - ext4 /dev/mapper/sglroot rw\n",
                encoding="utf-8",
            )
            no_opt = subprocess.run(
                ["sh", str(mission_chk), "--profile", "spaceros-rt", "--strict", "--json"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(no_opt.returncode, 0, no_opt.stdout + no_opt.stderr)
            self.assertEqual(json.loads(no_opt.stdout)["overall"], "PASS")

            # Removing status property from domain-idle-states/cluster-sleep-0 makes
            # it implicitly "okay" in Devicetree, triggering WARN / --strict FAIL.
            (idle_states / "cluster-sleep-0/status").unlink()
            idle_warn = subprocess.run(
                ["sh", str(mission_chk), "--profile", "spaceros-rt", "--strict", "--json"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(idle_warn.returncode, 1)
            idle_report = json.loads(idle_warn.stdout)
            rt_chk = [c for c in idle_report["checks"] if c["name"] == "rt-isolation"][0]
            self.assertEqual(rt_chk["status"], "WARN")
            self.assertIn("cluster-sleep-0=okay(implicit)", rt_chk["summary"])

            # Overlapping HK/RT CPU lists must be rejected with exit code 2.
            overlap = subprocess.run(
                ["sh", str(mission_chk), "--hk-cpus", "0-6", "--rt-cpus", "6-11"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(overlap.returncode, 2)


class TestJitterCheck(unittest.TestCase):
    def test_quick_execution_and_json_report(self):
        script = HOST_RT / "sgl-rt-jitter-check.py"
        with tempfile.TemporaryDirectory() as td:
            out_json = Path(td) / "jitter.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    "--samples",
                    "8",
                    "--interval-us",
                    "1000",
                    "--warmup",
                    "2",
                    "--output",
                    str(out_json),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            data = json.loads(proc.stdout)
            self.assertEqual(data, json.loads(out_json.read_text(encoding="utf-8")))
            self.assertEqual(data["tool"], "sgl-rt-jitter-check")
            self.assertEqual(data["clock"], "CLOCK_MONOTONIC")
            self.assertEqual(data["samples"], 8)
            self.assertEqual(data["interval_us"], 1000)
            self.assertTrue(data["passed"])
            self.assertLessEqual(data["min_us"], data["p50_us"])
            self.assertLessEqual(data["p50_us"], data["p95_us"])
            self.assertLessEqual(data["p95_us"], data["p99_us"])
            self.assertLessEqual(data["p99_us"], data["max_us"])

    def test_jitter_helpers(self):
        mod = runpy.run_path(str(HOST_RT / "sgl-rt-jitter-check.py"))
        self.assertEqual(mod["parse_cpulist"]("6-11"), [6, 7, 8, 9, 10, 11])
        self.assertEqual(mod["parse_cpulist"]("0,2-3"), [0, 2, 3])
        with self.assertRaises(ValueError):
            mod["parse_cpulist"]("5-2")
        summary = mod["summarize_latencies_ns"]([10_000, 20_000, 50_000, 1_200_000], 1000, max_threshold_us=500.0)
        self.assertEqual(summary["samples"], 4)
        self.assertEqual(summary["overruns"], 1)
        self.assertFalse(summary["passed"])
        self.assertEqual(summary["max_us"], 1200.0)

        for bad_thresh in ("0", "-5"):
            res = subprocess.run(
                [sys.executable, str(HOST_RT / "sgl-rt-jitter-check.py"), "--max-threshold-us", bad_thresh],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 2)


class TestDeviceTreeOverlay(unittest.TestCase):
    def test_dtso_and_base_dts_static_invariants(self):
        import hashlib

        self.assertEqual(hashlib.sha256(BASE_DTS.read_bytes()).hexdigest(), BASE_DTS_SHA256)
        txt = OVERLAY.read_text(encoding="utf-8")
        self.assertNotIn("\r\n", txt)
        self.assertIn("/dts-v1/;", txt)
        self.assertIn("/plugin/;", txt)
        for token in (
            "&cluster_cl5",
            "&domain_ss3",
            "&pcie6",
            "&pcie6_phy",
            "&{/soc@0/watchdog@17600000}",
            "&{/chosen}",
            'sgl,mission-profile = "spaceros-rt"',
        ):
            self.assertIn(token, txt)
        self.assertNotIn("gpio-reserved-ranges", txt)
        self.assertNotIn("kthread_cpus=", txt)
        self.assertIn(
            "isolcpus=nohz,domain,managed_irq,6-11 nohz_full=6-11 rcu_nocbs=6-11 irqaffinity=0-5 preempt=full threadirqs",
            txt,
        )

    def test_dtc_and_fdtoverlay_against_v74_mahua(self):
        cpp = _tool_path("cpp-13")
        dtc = _tool_path("dtc")
        fdtoverlay = _tool_path("fdtoverlay")
        if not (cpp and dtc and fdtoverlay and UPSTREAM_V74.is_dir()):
            self.skipTest("cpp-13, dtc, fdtoverlay, or upstream-ref/v7.4 not available")

        env = _tool_env()
        qcom = UPSTREAM_V74 / "arch/arm64/boot/dts/qcom"
        inc = UPSTREAM_V74 / "include"
        mahua = runpy.run_path(str(ROOT / "scripts/mahua.py"))
        audit = runpy.run_path(str(ROOT / "scripts/audit-v12.py"))

        with tempfile.TemporaryDirectory(prefix="sgl_dtso_test_") as td:
            tdir = Path(td)
            base_dts = tdir / "mahua-yoga.dts"
            base_pp = tdir / "mahua-yoga.pp"
            base_dtb = tdir / "mahua-yoga.dtb"
            ov_pp = tdir / "overlay.pp"
            ov_dtbo = tdir / "yoga-83qr-spaceros-rt.dtbo"
            merged = tdir / "merged.dtb"

            base_dts.write_text(mahua["adapt"](BASE_DTS.read_text(encoding="utf-8")), encoding="utf-8")
            subprocess.run(
                [cpp, "-nostdinc", "-I", str(qcom), "-I", str(inc), "-undef", "-D__DTS__",
                 "-x", "assembler-with-cpp", str(base_dts), "-o", str(base_pp)],
                env=env,
                check=True,
            )
            subprocess.run(
                [dtc, "-I", "dts", "-O", "dtb", "-@", "-b", "0", "-i", str(qcom), "-o", str(base_dtb), str(base_pp)],
                env=env,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [cpp, "-nostdinc", "-I", str(OVERLAY.parent), "-I", str(qcom), "-I", str(inc),
                 "-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(OVERLAY), "-o", str(ov_pp)],
                env=env,
                check=True,
            )
            subprocess.run(
                [dtc, "-I", "dts", "-O", "dtb", "-@", "-i", str(qcom), "-o", str(ov_dtbo), str(ov_pp)],
                env=env,
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [fdtoverlay, "-i", str(base_dtb), "-o", str(merged), str(ov_dtbo)],
                env=env,
                check=True,
                capture_output=True,
            )

            props = audit["nodes"](merged.read_bytes())
            audit["audit"](props)

            self.assertEqual(props["/cpus/domain-idle-states/cluster-sleep-0"]["status"], b"disabled\0")
            self.assertEqual(props["/cpus/domain-idle-states/domain-sleep-0"]["status"], b"disabled\0")
            self.assertEqual(props["/soc@0/pcie@1c00000"]["status"], b"disabled\0")
            self.assertEqual(props["/soc@0/phy@1c06000"]["status"], b"disabled\0")
            self.assertEqual(props["/soc@0/watchdog@17600000"]["status"], b"okay\0")
            self.assertEqual(struct.unpack(">I", props["/soc@0/watchdog@17600000"]["timeout-sec"])[0], 30)
            self.assertEqual(props["/chosen"]["sgl,mission-profile"], b"spaceros-rt\0")
            self.assertEqual(props["/chosen"]["sgl,housekeeping-cpus"], b"0-5\0")
            self.assertEqual(props["/chosen"]["sgl,realtime-cpus"], b"6-11\0")

            for path, node in props.items():
                if "/thermal-zones/" in path and node.get("type") == b"critical\0" and "temperature" in node:
                    temp_mc = struct.unpack(">I", node["temperature"])[0]
                    self.assertLessEqual(temp_mc, 115000, f"Critical trip > 115C at {path}")


if __name__ == "__main__":
    unittest.main()
