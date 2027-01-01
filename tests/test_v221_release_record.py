"""Tests for the v2.2.1-fastboot real-silicon release record and av1ecc helper."""
import hashlib
import json
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1]


class V221ReleaseRecordTests(unittest.TestCase):
    def test_v221_build_json_consistency(self):
        rec = json.loads((ROOT / "docs/results/v221-build.json").read_text())
        self.assertEqual(rec["release"], "SGL-83QR-v2.2.1-fastboot")
        cmd = rec["linux_source"]["cmdline"]
        for tok in (
            "quiet",
            "loglevel=3",
            "vt.default_utf8=1",
            "zram.num_devices=0",
            "pcie_aspm.policy=powersupersave",
            "nvme_core.default_ps_max_latency_us=5500",
        ):
            self.assertIn(tok, cmd)
        self.assertNotIn("earlycon=efifb", cmd)
        self.assertNotIn("systemd.log_target=console", cmd)
        ref_sha = hashlib.sha256((ROOT / rec["artifacts"]["YOGA.DTB"]["reference_dts"]).read_bytes()).hexdigest()
        self.assertEqual(ref_sha, rec["artifacts"]["YOGA.DTB"]["reference_dts_sha256"])

    def test_mahua_adapt_disable_undriven_av1ecc_option(self):
        mahua = runpy.run_path(str(ROOT / "scripts/mahua.py"))
        raw = (ROOT / "hardware/glymur-lenovo-yoga-slim7x.dts").read_text()
        default_dts = mahua["adapt"](raw)
        self.assertNotIn("&av1ecc", default_dts)
        v22_dts = mahua["adapt"](raw, host_only_usb=True, disable_undriven_av1ecc=True)
        self.assertIn('&av1ecc { status = "disabled"; };', v22_dts)

    def test_v221_hardware_boot_doc_lf_and_hashes(self):
        raw = (ROOT / "docs/results/v221-hardware-boot.md").read_bytes()
        self.assertNotIn(b"\r\n", raw)
        text = raw.decode("utf-8")
        self.assertIn("178ebf20772054c578f7e0ab9100c1a99afb986f5af3b707f7d6e2428253a9bc", text)
        self.assertIn("802c6b2fa9ba9ad5dfc965f0d456a577e4a59c1f14f454c209d2a283d3b8bc3e", text)
        self.assertIn("9da70b4cbd52748278071153c5018bb1bbf0f4b1f5794a0b54ac69d7b1b7c3ae", text)



    def test_v224_audio_record_consistency(self):
        rec = json.loads((ROOT / "docs/results/v224-audio-build.json").read_text())
        self.assertEqual(rec["release"], "SGL-83QR-v2.2.4-audio")
        for sym in (
            "CONFIG_QRTR_SMD=y",
            "CONFIG_RESET_GPIO=y",
            "CONFIG_GPIO_SHARED_PROXY=y",
        ):
            self.assertIn(sym, rec["linux_source"]["added_builtins_over_v221"])
        self.assertEqual(rec["verification"]["hardware_yoga_83qr"]["deferred_devices"], 0)
        self.assertEqual(len(rec["verification"]["hardware_yoga_83qr"]["soundwire_wsa8845_slaves"]), 4)
        ref_sha = hashlib.sha256((ROOT / rec["artifacts"]["YOGA.DTB"]["reference_dts"]).read_bytes()).hexdigest()
        self.assertEqual(ref_sha, rec["artifacts"]["YOGA.DTB"]["reference_dts_sha256"])
        doc = (ROOT / "docs/results/v224-audio-hardware-boot.md").read_bytes()
        self.assertNotIn(b"\r\n", doc)
        self.assertIn(b"f7f731128b51d341cec5ad70914ac101eb1b63542c16d77f9d88967e0d15a802", doc)



    def test_v225_deep_fastboot_record_and_sgl_power_xhci(self):
        rec = json.loads((ROOT / "docs/results/v225-deep-fastboot-build.json").read_text())
        self.assertEqual(rec["release"], "SGL-83QR-v2.2.5-deep-fastboot")
        cmd = rec["linux_source"]["cmdline"]
        self.assertIn("workqueue.power_efficient=1", cmd)
        self.assertIn("quiet", cmd)
        for dropped in ("clk_ignore_unused", "pd_ignore_unused", "regulator_ignore_unused"):
            self.assertNotIn(dropped, cmd)
        trial = rec["verification"]["hardware_yoga_83qr_usb_trial"]
        self.assertLess(trial["deep_usb_ultra_battery_plus_xhci_pm_watts"], trial["baseline_with_ignore_unused_watts"])
        self.assertFalse(trial["kernel_s2idle_freeze_safe"])
        doc = (ROOT / "docs/results/v225-deep-fastboot-hardware-boot.md").read_bytes()
        self.assertNotIn(b"\r\n", doc)
        self.assertIn(b"c1606f3e941dced06f7f41659f1b5479c5d42a7815b007ec59869b8cf5b3a9b2", doc)
        sp = (ROOT / "host/power/sgl-power").read_text(encoding="utf-8")
        self.assertIn("xhci-hcd.*/power/control", sp)
        self.assertIn('if [ -w "$_wq_path" ]', sp)


if __name__ == "__main__":
    unittest.main()
