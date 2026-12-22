"""Check the combined NVMe/Wi-Fi hardware policy and simulate the kernel build."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
full = runpy.run_path(str(HERE.parent / "scripts/full-kernel.py"))
fixture = runpy.run_path(str(HERE / "test_wifi_kernel.py"))
validate, build = full["validate"], full["build"]
WIFI = fixture["CONFIG"]
CONFIG = WIFI + "CONFIG_BLK_DEV_NVME=y\nCONFIG_NVME_CORE=y\n"
ORIGINAL = full["wifi"]["OUT"] / "v12/mahua-lenovo-yoga-slim7x.dtb"


class FullKernel(unittest.TestCase):
    def test_combined_policy(self):
        validate(CONFIG)
        for key in ("NVME_CORE", "BLK_DEV_NVME", "PCI_MSI", "PCIE_QCOM", "PHY_QCOM_QMP_PCIE",
                    "ATH12K", "RFKILL", "POWER_SEQUENCING_QCOM_WCN", "MHI_BUS", "CFG80211"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(CONFIG.replace(f"CONFIG_{key}=y\n", ""))
        for key in (*full["NVME_OFF"], "MODULES", "USB_STORAGE", "SCSI", "MHI_BUS_EP", "ATH12K_AHB"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(CONFIG + f"CONFIG_{key}=y\n")
        for config in (WIFI, fixture["INSTALL"], CONFIG + "CONFIG_NVME_CORE=y\n",
                       CONFIG + "CONFIG_OTHER=m\n", CONFIG.replace("rdinit=/init", "root=/dev/vda")):
            with self.assertRaises(ValueError):
                validate(config)

    def test_unverified_board(self):
        with self.assertRaisesRegex(ValueError, "v1.3 Mahua"):
            full["board"](b"unrelated")

    @unittest.skipUnless(ORIGINAL.is_file(), "Cached Mahua board unavailable")
    def test_cached_board_diff(self):
        original = ORIGINAL.read_bytes()
        result = full["board"](original)
        self.assertEqual(sha256(result).hexdigest(),
                         "d9cfa177335b50a9c8a3718dbdd555307b927a493815886e09dc07406d49df4f")
        nodes = full["audit"]["nodes"]
        expected = nodes(original)
        for name in ("/soc@0/pcie@1c00000", "/soc@0/phy@1c06000"):
            self.assertEqual(expected[name]["status"], b"okay\0")
            expected[name]["status"] = b"disabled\0"
        self.assertEqual(nodes(result), expected)
        with self.assertRaises(ValueError):
            full["board"](result)

    def test_build_from_verified_trial(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            src, stage, out = work / "linux-7.4", work / "stage", work / "out"
            trial = out / "wifi-01234567"
            for directory in (src, stage, trial):
                directory.mkdir(parents=True)
            (work / "linux-7.4.tar.xz").touch()
            cache = out / "wifi-components.json"
            original = {"wifi.config": WIFI.encode(), "Image": fixture["image"](WIFI)}
            for name, body in original.items():
                (trial / name).write_bytes(body)
            record = {"stage": trial.name, "sources": {}, "sha256": {
                name: sha256(body).hexdigest() for name, body in original.items()}}
            cache.write_text(json.dumps(record))
            obj = work / "full-yoga-kernel"
            calls = []

            def fake_run(*args):
                config = obj / ".config"
                if args[0] == "bash":
                    self.assertEqual(config.read_bytes(), WIFI.encode())
                    self.assertEqual(args[1:4], (src / "scripts/config", "--file", config))
                    self.assertEqual([k for flag, k in zip(args, args[1:]) if flag == "--enable"],
                                     ["BLK_DEV_NVME"])
                    return
                self.assertIn("O=" + str(obj), args)
                calls.append(args[-1])
                if args[-1] == "olddefconfig":
                    config.write_bytes(CONFIG.encode())
                if args[-1] == fault:
                    config.write_bytes(WIFI.encode())
                if args[-1] == "Image":
                    path = obj / "arch/arm64/boot/Image"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(fixture["image"](WIFI if fault == "stale" else CONFIG))

            with patch.dict(build.__globals__, WORK=work, SRC=src, run=fake_run), \
                    patch.dict(full["v1"], source=lambda: None), \
                    patch.dict(full["parts"]["read"].__globals__, CACHE=cache, OUT=out, sources=dict):
                with self.assertRaisesRegex(ValueError, "verified"):
                    build(stage, stage)
                for name, body in original.items():
                    (trial / name).write_bytes(b"corrupt")
                    with self.assertRaisesRegex(ValueError, "changed component"):
                        build(stage, trial)
                    (trial / name).write_bytes(body)
                self.assertFalse(obj.exists())
                for fault in ("olddefconfig", "Image", "stale"):
                    calls.clear()
                    with self.subTest(fault=fault), self.assertRaises(ValueError):
                        build(stage, trial)
                    self.assertEqual(len(calls), 1 if fault == "olddefconfig" else 2)
                    self.assertFalse(list(stage.iterdir()))
                fault = None
                self.assertEqual(build(stage, trial), stage / "Image")
                self.assertEqual((stage / "full.config").read_bytes(), CONFIG.encode())
                for name, body in original.items():
                    self.assertEqual((trial / name).read_bytes(), body)
                with self.assertRaisesRegex(ValueError, "already exists"):
                    build(stage, trial)


if __name__ == "__main__":
    unittest.main()
