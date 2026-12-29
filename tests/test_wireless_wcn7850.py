"""Tests for WCN7850 DT validation, overlay compilation, kernel symbols, and host scripts."""
import hashlib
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

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
OVERLAY = ROOT / "hardware/overlays/yoga-83qr-wcn7850-tune.dtso"
BASE_DTS = ROOT / "hardware/glymur-lenovo-yoga-slim7x.dts"
KERNEL_FRAG = ROOT / "kernel/wireless-wcn7850.txt"
HOST_DIR = ROOT / "host/wireless"
WIRELESS_KAS = ROOT / "kas/yoga-83qr-wireless.yml"
WIRELESS_INC = ROOT / "meta-sgl-lenovo-glymur/recipes-core/images/sgl-yoga-wireless-bt.inc"

EXPECTED_BASE_SHA = "daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c"

wdt = runpy.run_path(str(SCRIPTS / "check-wireless-dt.py"))
audit_v12 = runpy.run_path(str(SCRIPTS / "audit-v12.py"))
hw_boot = runpy.run_path(str(SCRIPTS / "hw-boot.py"))
wifi_fw = runpy.run_path(str(SCRIPTS / "wifi-firmware.py"))
profile_hooks = runpy.run_path(str(ROOT / "tests/test_install_profiles.py"))

SWARM_TOOLS = Path.home() / "sgl-swarm/tools/root"
LINUX_REF = Path.home() / "sgl-swarm/upstream-ref/v7.4"


def _tool_env():
    env = os.environ.copy()
    if SWARM_TOOLS.is_dir():
        env["PATH"] = f"{SWARM_TOOLS}/usr/bin:{SWARM_TOOLS}/bin:{env.get('PATH', '')}"
        ld = env.get("LD_LIBRARY_PATH", "")
        extra = f"{SWARM_TOOLS}/usr/lib/x86_64-linux-gnu:{SWARM_TOOLS}/usr/lib"
        env["LD_LIBRARY_PATH"] = f"{extra}:{ld}" if ld else extra
    return env


def _has_dt_tools():
    env = _tool_env()
    cpp = shutil.which("cpp-13", path=env["PATH"]) or shutil.which("gcc", path=env["PATH"])
    dtc = shutil.which("dtc", path=env["PATH"])
    fdtoverlay = shutil.which("fdtoverlay", path=env["PATH"])
    return bool(cpp and dtc and fdtoverlay and (LINUX_REF / "arch/arm64/boot/dts/qcom/mahua.dtsi").is_file())


def _u32(val):
    return struct.pack(">I", val)


def _u32s(*vals):
    return struct.pack(f">{len(vals)}I", *vals)


def _cstrs(*items):
    return b"".join(s.encode("ascii") + b"\0" for s in items)


def _synthetic_props():
    """Construct a minimal valid DT property map satisfying check-wireless-dt.audit()."""
    next_ph = 1

    def ph():
        nonlocal next_ph
        val = _u32(next_ph)
        next_ph += 1
        return val

    tlmm_ph = ph()
    smmu_ph = ph()
    gic_ph = ph()
    wcn_3p3_ph = ph()
    wcn_0p95_ph = ph()
    l15b_ph = ph()
    l1c_ph = ph()
    l4f_ph = ph()
    pcie4_phy_ph = ph()
    pcie6_phy_ph = ph()
    wwan_ph = ph()
    pin_sw_en_ph = ph()
    pin_wlan_bt_ph = ph()
    pin_pcie4_ph = ph()
    pin_uart14_ph = ph()
    pin_wwan_ph = ph()
    pin_pcie6_ph = ph()

    ldo_phs = {name: ph() for name in wdt["WCN_PMU_LDOS"]}

    props = {
        "/": {"compatible": b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0"},
        "/aliases": {"serial1": wdt["UART14"].encode("ascii") + b"\0"},
        wdt["TLMM"]: {
            "phandle": tlmm_ph,
            "gpio-reserved-ranges": _u32s(*wdt["EXPECTED_RESERVED_GPIOS"]),
        },
        f"{wdt['TLMM']}/wcn-sw-en-state": {"phandle": pin_sw_en_ph, "pins": _cstrs("gpio94")},
        f"{wdt['TLMM']}/wcn-wlan-bt-en-state": {
            "phandle": pin_wlan_bt_ph,
            "pins": _cstrs("gpio116", "gpio117"),
        },
        f"{wdt['TLMM']}/pcie4-default-state": {"phandle": pin_pcie4_ph},
        f"{wdt['TLMM']}/pcie4-default-state/perst-n-pins": {"pins": _cstrs("gpio146")},
        f"{wdt['TLMM']}/pcie4-default-state/clkreq-n-pins": {"pins": _cstrs("gpio147")},
        f"{wdt['TLMM']}/pcie4-default-state/wake-n-pins": {"pins": _cstrs("gpio148")},
        f"{wdt['TLMM']}/qup-uart14-default-state": {"phandle": pin_uart14_ph},
        f"{wdt['TLMM']}/qup-uart14-default-state/cts-pins": {"pins": _cstrs("gpio56")},
        f"{wdt['TLMM']}/qup-uart14-default-state/rts-pins": {"pins": _cstrs("gpio57")},
        f"{wdt['TLMM']}/qup-uart14-default-state/tx-pins": {"pins": _cstrs("gpio58")},
        f"{wdt['TLMM']}/qup-uart14-default-state/rx-pins": {"pins": _cstrs("gpio59")},
        f"{wdt['TLMM']}/wwan-reg-en-state": {"phandle": pin_wwan_ph, "pins": _cstrs("gpio246")},
        f"{wdt['TLMM']}/pcie6-default-state": {"phandle": pin_pcie6_ph},
        f"{wdt['TLMM']}/pcie6-default-state/perst-n-pins": {"pins": _cstrs("gpio149")},
        f"{wdt['TLMM']}/pcie6-default-state/clkreq-n-pins": {"pins": _cstrs("gpio150")},
        f"{wdt['TLMM']}/pcie6-default-state/wake-n-pins": {"pins": _cstrs("gpio151")},
        wdt["SMMU"]: {"phandle": smmu_ph},
        wdt["WCN_3P3"]: {
            "phandle": wcn_3p3_ph,
            "compatible": b"regulator-fixed\0",
            "regulator-name": b"VREG_WCN_3P3\0",
            "regulator-min-microvolt": _u32(3300000),
            "regulator-max-microvolt": _u32(3300000),
            "enable-active-high": b"",
            "gpio": tlmm_ph + _u32s(94, 0),
            "pinctrl-0": pin_sw_en_ph,
        },
        wdt["WCN_0P95"]: {
            "phandle": wcn_0p95_ph,
            "compatible": b"regulator-fixed\0",
            "regulator-name": b"VREG_WCN_0P95\0",
            "regulator-min-microvolt": _u32(950000),
            "regulator-max-microvolt": _u32(950000),
            "vin-supply": wcn_3p3_ph,
        },
        wdt["VREG_L15B_E0"]: {
            "phandle": l15b_ph,
            "regulator-name": b"vreg_l15b_e0\0",
            "regulator-min-microvolt": _u32(1800000),
            "regulator-max-microvolt": _u32(1800000),
        },
        wdt["VREG_L1C_E1"]: {
            "phandle": l1c_ph,
            "regulator-min-microvolt": _u32(912000),
            "regulator-max-microvolt": _u32(912000),
        },
        wdt["VREG_L4F_E1"]: {
            "phandle": l4f_ph,
            "regulator-min-microvolt": _u32(1200000),
            "regulator-max-microvolt": _u32(1200000),
        },
        wdt["WCN_PMU"]: {
            "compatible": b"qcom,wcn7850-pmu\0",
            "status": b"okay\0",
            "vdd-supply": wcn_0p95_ph,
            "vddio-supply": l15b_ph,
            "vddaon-supply": l15b_ph,
            "vdddig-supply": l15b_ph,
            "vddrfa1p2-supply": l15b_ph,
            "vddrfa1p8-supply": l15b_ph,
            "wlan-enable-gpios": tlmm_ph + _u32s(117, 0),
            "bt-enable-gpios": tlmm_ph + _u32s(116, 0),
            "pinctrl-0": pin_wlan_bt_ph,
        },
        wdt["PCIE4"]: {
            "status": b"okay\0",
            "linux,pci-domain": _u32(4),
            "iommu-map": _u32(0) + smmu_ph + _u32s(0x400, 0x100),
            "msi-map": _u32(0) + gic_ph + _u32s(0x400, 0x100),
            "reg": _u32s(0, 0x1bf0000, 0, 0x4000),
            "ranges": _u32s(0x82000000, 0, 0x70000000, 0, 0x70000000, 0, 0x01000000),
            "pinctrl-0": pin_pcie4_ph,
        },
        wdt["PCIE4_PHY"]: {
            "phandle": pcie4_phy_ph,
            "status": b"okay\0",
            "vdda-phy-supply": l1c_ph,
            "vdda-pll-supply": l4f_ph,
        },
        wdt["PCIE4_PORT0"]: {
            "status": b"okay\0",
            "phys": pcie4_phy_ph,
            "reset-gpios": tlmm_ph + _u32s(146, 1),
            "wake-gpios": tlmm_ph + _u32s(148, 1),
        },
        wdt["WIFI_NODE"]: {
            "status": b"okay\0",
            "compatible": b"pci17cb,1107\0",
            "reg": _u32s(0x10000, 0, 0, 0, 0),
            **{prop: ldo_phs[ldo] for prop, ldo in wdt["WIFI_SUPPLIES"].items()},
        },
        wdt["UART14"]: {
            "status": b"okay\0",
            "compatible": b"qcom,geni-uart\0",
            "pinctrl-0": pin_uart14_ph,
        },
        wdt["BT_NODE"]: {
            "status": b"okay\0",
            "compatible": b"qcom,wcn7850-bt\0",
            "max-speed": _u32(3200000),
            **{prop: ldo_phs[ldo] for prop, ldo in wdt["BT_SUPPLIES"].items()},
        },
        wdt["WWAN_REG"]: {
            "phandle": wwan_ph,
            "regulator-min-microvolt": _u32(3300000),
            "regulator-max-microvolt": _u32(3300000),
            "gpio": tlmm_ph + _u32s(246, 0),
            "pinctrl-0": pin_wwan_ph,
        },
        wdt["PCIE6"]: {
            "status": b"disabled\0",
            "linux,pci-domain": _u32(6),
            "iommu-map": _u32(0) + smmu_ph + _u32s(0x600, 0x100),
            "msi-map": _u32(0) + gic_ph + _u32s(0x600, 0x100),
            "reg": _u32s(0, 0x1c00000, 0, 0x4000),
            "ranges": _u32s(0x82000000, 0, 0x72000000, 0, 0x72000000, 0, 0x01000000),
            "vddpe-3v3-supply": wwan_ph,
            "pinctrl-0": pin_pcie6_ph,
        },
        wdt["PCIE6_PHY"]: {
            "phandle": pcie6_phy_ph,
            "status": b"disabled\0",
        },
        wdt["PCIE6_PORT0"]: {
            "status": b"disabled\0",
            "phys": pcie6_phy_ph,
            "reset-gpios": tlmm_ph + _u32s(149, 1),
            "wake-gpios": tlmm_ph + _u32s(151, 1),
        },
    }
    for ldo_name, reg_name in wdt["WCN_PMU_LDOS"].items():
        props[f"{wdt['WCN_PMU']}/regulators/{ldo_name}"] = {
            "phandle": ldo_phs[ldo_name],
            "regulator-name": reg_name.encode("ascii") + b"\0",
        }
    return props


class WirelessDtAuditTests(unittest.TestCase):
    def test_synthetic_valid_tree(self):
        summary = wdt["audit"](_synthetic_props(), require_pcie6_disabled=True)
        self.assertEqual(summary, {
            "pmu_ldos": 10,
            "wifi_supplies": 9,
            "bt_supplies": 7,
            "pcie6_status": "disabled",
        })

    def test_rejects_ec_reset_gpio65_tampering(self):
        props = _synthetic_props()
        props[wdt["TLMM"]]["gpio-reserved-ranges"] = _u32s(4, 4, 10, 2, 44, 4, 66, 1)
        with self.assertRaisesRegex(ValueError, "GPIO 65"):
            wdt["audit"](props)

    def test_rejects_wrong_bt_baud_and_missing_supply(self):
        props = _synthetic_props()
        props[wdt["BT_NODE"]]["max-speed"] = _u32(115200)
        with self.assertRaisesRegex(ValueError, "max-speed"):
            wdt["audit"](props)

        props = _synthetic_props()
        del props[wdt["WIFI_NODE"]]["vddpcie1p8-supply"]
        with self.assertRaisesRegex(ValueError, "vddpcie1p8-supply"):
            wdt["audit"](props)

    def test_rejects_pcie6_overlap_or_enabled_when_required_disabled(self):
        props = _synthetic_props()
        props[wdt["PCIE6"]]["status"] = b"okay\0"
        props[wdt["PCIE6_PHY"]]["status"] = b"okay\0"
        self.assertEqual(wdt["audit"](props, require_pcie6_disabled=False)["pcie6_status"], "okay")
        with self.assertRaisesRegex(ValueError, "disabled"):
            wdt["audit"](props, require_pcie6_disabled=True)

        for desc, mut in [
            ("domain", lambda p: p[wdt["PCIE6"]].__setitem__("linux,pci-domain", _u32(4))),
            ("iommu", lambda p: p[wdt["PCIE6"]].__setitem__(
                "iommu-map", p[wdt["PCIE4"]]["iommu-map"])),
            ("wifi_child", lambda p: p.__setitem__(
                f"{wdt['PCIE6_PORT0']}/wifi@0", {"compatible": b"pci17cb,1107\0"})),
            ("shared_rail", lambda p: p[wdt["PCIE6"]].__setitem__(
                "vdd-supply", p[wdt["WCN_0P95"]]["phandle"])),
        ]:
            bad = _synthetic_props()
            mut(bad)
            with self.subTest(case=desc), self.assertRaises(ValueError):
                wdt["audit"](bad)

    def test_rejects_out_of_spec_regulator_voltage(self):
        props = _synthetic_props()
        props[wdt["WCN_3P3"]]["regulator-max-microvolt"] = _u32(6000000)
        with self.assertRaisesRegex(ValueError, "voltage"):
            wdt["audit"](props)


class OverlayAndBoardTests(unittest.TestCase):
    def test_base_dts_sha_and_overlay_headers(self):
        self.assertEqual(hashlib.sha256(BASE_DTS.read_bytes()).hexdigest(), EXPECTED_BASE_SHA)
        raw_ov = OVERLAY.read_bytes()
        self.assertNotIn(b"\r\n", raw_ov)
        text = raw_ov.decode("utf-8")
        self.assertIn("/dts-v1/;", text)
        self.assertIn("/plugin/;", text)
        self.assertIn("max-speed = <3200000>;", text)
        self.assertIn("t-power-on-us = <100>;", text)

    @unittest.skipUnless(_has_dt_tools(), "Requires cpp-13/dtc/fdtoverlay and upstream v7.4 ref")
    def test_dtc_fdtoverlay_and_check_wireless_dt_cli(self):
        env = _tool_env()
        mahua = runpy.run_path(str(SCRIPTS / "mahua.py"))
        adapted = mahua["adapt"](BASE_DTS.read_text(encoding="utf-8"))
        qcom = LINUX_REF / "arch/arm64/boot/dts/qcom"
        inc = LINUX_REF / "include"

        with tempfile.TemporaryDirectory(prefix="sgl-test-wdt-") as td:
            tdir = Path(td)
            base_dts = tdir / "base.dts"
            base_pp = tdir / "base.pp"
            base_dtb = tdir / "base.dtb"
            ov_pp = tdir / "ov.pp"
            ov_dtbo = tdir / "ov.dtbo"
            merged_dtb = tdir / "merged.dtb"

            base_dts.write_text(adapted, encoding="utf-8")
            subprocess.run(
                ["cpp-13", "-nostdinc", "-I", str(ROOT / "hardware"), "-I", str(qcom),
                 "-I", str(inc), "-undef", "-D__DTS__", "-x", "assembler-with-cpp",
                 str(base_dts), "-o", str(base_pp)],
                env=env, check=True, capture_output=True, text=True,
            )
            subprocess.run(
                ["dtc", "-q", "-I", "dts", "-O", "dtb", "-@", "-b", "0",
                 "-i", str(qcom), "-o", str(base_dtb), str(base_pp)],
                env=env, check=True, capture_output=True, text=True,
            )
            subprocess.run(
                ["cpp-13", "-nostdinc", "-I", str(ROOT / "hardware"), "-I", str(qcom),
                 "-I", str(inc), "-undef", "-D__DTS__", "-x", "assembler-with-cpp",
                 str(OVERLAY), "-o", str(ov_pp)],
                env=env, check=True, capture_output=True, text=True,
            )
            subprocess.run(
                ["dtc", "-q", "-I", "dts", "-O", "dtb", "-@",
                 "-i", str(qcom), "-o", str(ov_dtbo), str(ov_pp)],
                env=env, check=True, capture_output=True, text=True,
            )
            subprocess.run(
                ["fdtoverlay", "-i", str(base_dtb), "-o", str(merged_dtb), str(ov_dtbo)],
                env=env, check=True, capture_output=True, text=True,
            )

            props = audit_v12["nodes"](merged_dtb.read_bytes())
            audit_v12["audit"](props)

            summary = wdt["audit_dtb"](merged_dtb, require_pcie6_disabled=False)
            self.assertEqual(summary["pmu_ldos"], 10)
            self.assertEqual(summary["wifi_supplies"], 9)
            self.assertEqual(summary["bt_supplies"], 7)

            uart14 = props[wdt["UART14"]]
            self.assertIn("wakeup-source", uart14)
            self.assertEqual(uart14["pinctrl-0"], props[f"{wdt['TLMM']}/qup-uart14-default-state"]["phandle"])
            bt = props[wdt["BT_NODE"]]
            self.assertEqual(bt["compatible"], b"qcom,wcn7850-bt\0")
            self.assertEqual(struct.unpack(">I", bt["max-speed"])[0], 3200000)

            pcie4 = props[wdt["PCIE4"]]
            pcie4_port0 = props[wdt["PCIE4_PORT0"]]
            self.assertIn("wakeup-source", pcie4)
            self.assertIn("wakeup-source", pcie4_port0)
            self.assertEqual(struct.unpack(">I", pcie4_port0["t-power-on-us"])[0], 100)

            for path, node in props.items():
                if "/thermal-zones/" in path and node.get("type") == b"critical\0" and "temperature" in node:
                    temp_mc = struct.unpack(">I", node["temperature"])[0]
                    self.assertLessEqual(temp_mc, 115000, f"{path} exceeded 115 C")

            cli = subprocess.run(
                [sys.executable, str(SCRIPTS / "check-wireless-dt.py"),
                 "--linux-ref", str(LINUX_REF), "--overlay", str(OVERLAY)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(cli.returncode, 0, cli.stderr)
            self.assertIn("PASS wireless DT check:", cli.stdout)


class KernelAndHostAssetsTests(unittest.TestCase):
    def test_kernel_wireless_fragment_symbols(self):
        raw = KERNEL_FRAG.read_bytes()
        self.assertNotIn(b"\r\n", raw)
        syms = [ln.strip() for ln in raw.decode("utf-8").splitlines()
                if ln.strip() and not ln.strip().startswith("#")]
        self.assertEqual(len(syms), len(set(syms)), "Duplicate kernel symbols in wireless-wcn7850.txt")
        required = {
            "NET", "WIRELESS", "WLAN", "RFKILL", "CFG80211", "MAC80211",
            "CFG80211_REQUIRE_SIGNED_REGDB", "PCIE_QCOM", "PHY_QCOM_QMP_PCIE",
            "POWER_SEQUENCING_QCOM_WCN", "QRTR_MHI", "MHI_BUS", "ATH12K",
            "FW_LOADER", "FW_LOADER_SYSFS",
            "BT", "BT_BREDR", "BT_LE", "BT_RFCOMM", "BT_HIDP",
            "BT_HCIUART", "BT_HCIUART_SERDEV", "BT_HCIUART_QCA", "BT_QCA",
            "SERIAL_DEV_BUS", "SERIAL_QCOM_GENI", "UHID",
        }
        self.assertTrue(required <= set(syms))
        forbidden = {"MODULES", "ATH12K_AHB", "MHI_BUS_EP",
                     "FW_LOADER_USER_HELPER_FALLBACK", "PCI_PWRCTRL_TC9563"}
        self.assertTrue(forbidden.isdisjoint(syms))

    def test_host_files_lf_and_firmware_lists_match_repo(self):
        for name in ("90-sgl-wifi-ps.conf", "README.md", "sgl-bt-setup", "sgl-wireless-diag"):
            path = HOST_DIR / name
            self.assertTrue(path.is_file(), f"Missing {path}")
            self.assertNotIn(b"\r\n", path.read_bytes(), f"CRLF line endings in {name}")

        ps_conf = (HOST_DIR / "90-sgl-wifi-ps.conf").read_text(encoding="utf-8")
        self.assertIn("[connection]", ps_conf)
        self.assertRegex(ps_conf, r"(?m)^wifi\.powersave\s*=\s*2$")

        bt_setup = (HOST_DIR / "sgl-bt-setup").read_text(encoding="utf-8")
        diag = (HOST_DIR / "sgl-wireless-diag").read_text(encoding="utf-8")

        expected_qca = set(hw_boot["QCA"]) | set(hw_boot["NOTICES"])
        m_bt = re.search(r'^QCA_FILES="([^"]+)"', bt_setup, re.M)
        self.assertIsNotNone(m_bt)
        self.assertEqual(set(m_bt.group(1).split()), expected_qca)
        self.assertIn("hmtbtfw20.tlv hmtnv20.bin", diag)
        for fname in expected_qca:
            self.assertIn(fname, diag)
        for fname in wifi_fw["FILES"]:
            self.assertIn(fname, diag)

    @unittest.skipUnless(os.name == "posix", "Requires POSIX shell")
    def test_host_scripts_syntax_and_cli(self):
        diag = HOST_DIR / "sgl-wireless-diag"
        bt = HOST_DIR / "sgl-bt-setup"
        shells = ["sh"] + (["bash"] if shutil.which("bash") else [])
        for script in (diag, bt):
            for sh_bin in shells:
                res = subprocess.run([sh_bin, "-n", str(script)], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, f"{sh_bin} -n {script.name}: {res.stderr}")

        for script in (diag, bt):
            h = subprocess.run(["sh", str(script), "--help"], capture_output=True, text=True)
            self.assertEqual(h.returncode, 0, h.stderr)
            self.assertIn("Usage:", h.stdout)
            bad = subprocess.run(["sh", str(script), "--unknown-flag"], capture_output=True, text=True)
            self.assertEqual(bad.returncode, 2)

        for args in (["smoke", "bad"], ["smoke", "2"], ["smoke", "61"], ["pair"], ["pair", "not-a-mac"]):
            res = subprocess.run(["sh", str(bt), *args], capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0, f"Expected failure for sgl-bt-setup {args}")

        st = subprocess.run(["sh", str(bt), "status"], capture_output=True, text=True)
        self.assertEqual(st.returncode, 0, st.stderr)
        self.assertIn("SGL Yoga 83QR Bluetooth Status", st.stdout)

        diag_run = subprocess.run(["sh", str(diag)], capture_output=True, text=True)
        self.assertEqual(diag_run.returncode, 0, diag_run.stderr)
        for header in ("RFKill", "PCIe4 & WCN7850 Wi-Fi 7",
                       "Regulatory Domain & NetworkManager",
                       "UART14 & Bluetooth",
                       "Firmware & Regulatory Database", "Summary:"):
            self.assertIn(header, diag_run.stdout)

        diag_text = diag.read_text(encoding="utf-8")
        self.assertNotIn("--endian=", diag_text)
        m_be32 = re.search(r"read_be32\(\)\s*\{.*?\n\}", diag_text, re.S)
        self.assertIsNotNone(m_be32)
        with tempfile.TemporaryDirectory() as td:
            be_file = Path(td) / "max-speed"
            be_file.write_bytes(struct.pack(">I", 3200000))
            be_res = subprocess.run(
                ["sh", "-c", f'{m_be32.group(0)}\nread_be32 "$1"', "sh", str(be_file)],
                capture_output=True, text=True,
            )
            self.assertEqual(be_res.returncode, 0, be_res.stderr)
            self.assertEqual(be_res.stdout.strip(), "3200000")

            empty_file = Path(td) / "empty"
            empty_file.write_bytes(b"")
            bad_res = subprocess.run(
                ["sh", "-c", f'{m_be32.group(0)}\nread_be32 "$1"', "sh", str(empty_file)],
                capture_output=True, text=True,
            )
            self.assertNotEqual(bad_res.returncode, 0)

        self.assertIn("chown 0:0", bt.read_text(encoding="utf-8"))

        if os.geteuid() != 0:
            with tempfile.TemporaryDirectory() as td:
                req_root = subprocess.run(["sh", str(bt), "stage-qca", td],
                                          capture_output=True, text=True)
                self.assertNotEqual(req_root.returncode, 0)
                self.assertIn("root", req_root.stderr)


class BluezYoctoIntegrationTests(unittest.TestCase):
    def test_kas_wireless_profile_is_additive(self):
        raw_kas = WIRELESS_KAS.read_bytes()
        raw_inc = WIRELESS_INC.read_bytes()
        self.assertNotIn(b"\r\n", raw_kas)
        self.assertNotIn(b"\r\n", raw_inc)
        kas_text = raw_kas.decode("utf-8")
        inc_text = raw_inc.decode("utf-8")

        self.assertIn("    - kas/yoga-83qr-wifi.yml", kas_text)
        self.assertIn('DISTRO_FEATURES:append = " bluetooth"', kas_text)
        self.assertIn('PACKAGECONFIG:append:pn-bluez5 = " readline systemd tools"', kas_text)
        for target in ("sgl-yoga-wifi", "sgl-yoga-luks-desktop"):
            self.assertIn(f"IMAGE_INSTALL:append:pn-{target} =", kas_text)
            line = re.search(rf'IMAGE_INSTALL:append:pn-{re.escape(target)} = "([^"]+)"', kas_text)
            self.assertIsNotNone(line)
            pkgs = line.group(1).split()
            self.assertTrue({"bluez5", "bluez5-noinst-tools", "util-linux-rfkill", "iw",
                             "wireless-regdb-static"} <= set(pkgs))
            self.assertNotIn("linux-firmware", pkgs)

        inc_install = re.search(r'IMAGE_INSTALL:append = "([^"]+)"', inc_text, re.S)
        self.assertIsNotNone(inc_install)
        inc_pkgs = inc_install.group(1).replace("\\", " ").split()
        self.assertTrue({"bluez5", "bluez5-noinst-tools", "util-linux-rfkill", "iw",
                         "wireless-regdb-static"} <= set(inc_pkgs))
        self.assertNotIn("linux-firmware", inc_pkgs)

    def test_wireless_bt_rootfs_postprocess_hook(self):
        inc_text = WIRELESS_INC.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            required = (
                "usr/bin/bluetoothctl",
                "usr/sbin/rfkill",
                "usr/sbin/iw",
                "usr/lib/systemd/system/bluetooth.service",
                "usr/lib/firmware/regulatory.db",
                "usr/lib/firmware/regulatory.db.p7s",
                "usr/libexec/bluetooth/bluetoothd",
                "usr/share/dbus-1/system.d/bluetooth.conf",
            )
            for rel in required:
                profile_hooks["fixture"](root, rel)
            profile_hooks["run_hook"](inc_text, root)

            for missing_rel, err_pat in (
                ("usr/libexec/bluetooth/bluetoothd", "bluetoothd"),
                ("usr/share/dbus-1/system.d/bluetooth.conf", "bluetooth.conf"),
                ("usr/lib/systemd/system/bluetooth.service", "bluetooth.service"),
            ):
                (root / missing_rel).unlink()
                with self.subTest(missing=missing_rel), self.assertRaisesRegex(ValueError, err_pat):
                    profile_hooks["run_hook"](inc_text, root)
                profile_hooks["fixture"](root, missing_rel)


if __name__ == "__main__":
    unittest.main()
