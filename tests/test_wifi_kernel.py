"""Exercise the Wi-Fi RAM-kernel gates without invoking Linux or touching a disk device."""
import gzip
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
wifi = runpy.run_path(str(HERE.parent / "scripts/wifi-kernel.py"))
validate, build = wifi["validate"], wifi["build"]
INSTALL = runpy.run_path(str(HERE / "test_install_kernel.py"))["CONFIG"]
CONFIG = INSTALL.replace("CONFIG_BLK_DEV_NVME=y\n", "").replace("CONFIG_NVME_CORE=y\n", "")
CONFIG += "".join(f"CONFIG_{k}=y\n" for k in wifi["WIFI"] + wifi["SELECTED"]
                  if f"CONFIG_{k}=y\n" not in CONFIG)
CONFIG += 'CONFIG_EXTRA_FIRMWARE=""\n'


def image(config):
    efi = runpy.run_path(str(HERE / "test_iso.py"))["payloads"]()["EFI/BOOT/BOOTAA64.EFI"]
    return (efi + (wifi["CMD"] + "\0").encode("utf-16le") +
            b"IKCFG_ST" + gzip.compress(config.encode()) + b"IKCFG_ED")


class WifiKernel(unittest.TestCase):
    def test_wifi_policy(self):
        validate(CONFIG)
        self.assertEqual(set(wifi["EXCEPTIONS"]), {"PCI", "PCIE_QCOM"})
        for key in ("ATH12K", "MAC80211", "CFG80211", "RFKILL", "MHI_BUS", "QRTR_MHI",
                    "QCOM_QMI_HELPERS", "POWER_SEQUENCING_QCOM_WCN", "QCOM_SCM",
                    "PCI_PWRCTRL_GENERIC", "PCIE_QCOM", "PHY_QCOM_QMP_PCIE",
                    "FW_LOADER_SYSFS", "CFG80211_REQUIRE_SIGNED_REGDB", "INET", "PACKET"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(CONFIG.replace(f"CONFIG_{key}=y\n", ""))
        for line in ("CONFIG_BLK_DEV_NVME=y", "CONFIG_NVME_CORE=y", "CONFIG_MODULES=y",
                     "CONFIG_USB_STORAGE=y", "CONFIG_ATH12K_AHB=y", "CONFIG_UNRELATED=m",
                     "CONFIG_ATH12K=y", "CONFIG_SCSI=y", "CONFIG_MMC=y"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                validate(CONFIG + line + "\n")
        with self.assertRaises(ValueError):
            validate(CONFIG.replace("/YOGA.DTB", "/OTHER.DTB"))
        with self.assertRaises(ValueError):
            validate(CONFIG.replace('EXTRA_FIRMWARE=""', 'EXTRA_FIRMWARE="local.bin"'))

    def test_cached_config_and_mock_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            out, src, stage = work / "out", work / "linux-7.4", work / "stage"
            cache = out / "installer-x77256zj"
            for path in (src, stage, cache):
                path.mkdir(parents=True)
            (work / "linux-7.4.tar.xz").touch()
            original, cached = cache / "install.config", cache / "Image"
            cached.write_bytes(image(INSTALL))
            record = work / "v13-build.json"
            record.write_text(json.dumps({"sha256": {
                "Image": sha256(cached.read_bytes()).hexdigest(),
                "install.config": sha256(INSTALL.encode()).hexdigest(),
            }}))
            obj = work / "wifi-yoga-kernel"
            calls = []

            def fake_run(*args):
                config = obj / ".config"
                if args[0] == "bash":
                    self.assertEqual(args[1:4], (src / "scripts/config", "--file", config))
                    self.assertEqual(config.read_bytes(), INSTALL.encode())
                    enabled = {k for flag, k in zip(args, args[1:]) if flag == "--enable"}
                    disabled = {k for flag, k in zip(args, args[1:]) if flag == "--disable"}
                    self.assertTrue({"ATH12K", "RFKILL", "POWER_SEQUENCING_QCOM_WCN"} <= enabled)
                    self.assertTrue({"BLK_DEV_NVME", "NVME_CORE", "MODULES"} <= disabled)
                    return
                self.assertIn("O=" + str(obj), args)
                calls.append(args[-1])
                if args[-1] == "olddefconfig":
                    config.write_bytes(CONFIG.encode())
                if args[-1] == fault:
                    config.write_bytes((CONFIG + "CONFIG_BLK_DEV_NVME=y\n").encode())
                if args[-1] == "Image":
                    output = obj / "arch/arm64/boot/Image"
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output.write_bytes(image(INSTALL if fault == "stale" else CONFIG))

            context = dict(WORK=work, OUT=out, SRC=src, RECORD=record, run=fake_run)
            with patch.dict(build.__globals__, context), patch.dict(wifi["v1"], source=lambda: None):
                self.assertEqual(wifi["baseline"](), INSTALL.encode())
                cached.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "Image hash mismatch"):
                    build(stage)
                original.write_bytes(CONFIG.encode())
                with self.assertRaisesRegex(ValueError, "config hash mismatch"):
                    build(stage)
                self.assertFalse(obj.exists())
                original.write_bytes(INSTALL.encode())
                for fault in ("olddefconfig", "Image", "stale"):
                    calls.clear()
                    with self.subTest(fault=fault), self.assertRaises(ValueError):
                        build(stage)
                    self.assertEqual(len(calls), 1 if fault == "olddefconfig" else 2)
                    self.assertFalse(list(stage.iterdir()))
                fault = None
                self.assertEqual(build(stage), stage / "Image")
                self.assertEqual((stage / "wifi.config").read_bytes(), CONFIG.encode())
                self.assertEqual(original.read_bytes(), INSTALL.encode())
                with self.assertRaisesRegex(ValueError, "already exists"):
                    build(stage)


if __name__ == "__main__":
    unittest.main()
