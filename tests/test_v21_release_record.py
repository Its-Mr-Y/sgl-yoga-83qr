"""Tests for the v2.1 hardware-verified release record and host-only USB DTB helper."""
import hashlib
import json
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1]


class V21ReleaseRecordTests(unittest.TestCase):
    def test_v21_build_json_matches_repo_assets(self):
        rec = json.loads((ROOT / "docs/results/v21-build.json").read_text())
        self.assertEqual(rec["release"], "SGL-83QR-v2.1-ALL-PRs")
        self.assertTrue(rec["linux_source"]["modules_disabled"])
        self.assertIn("zram.num_devices=0", rec["linux_source"]["cmdline"])
        self.assertEqual(len(rec["prs_included"]), 14)

        for rel in (
            *rec["linux_source"]["patches"],
            *rec["dtb"]["baked_overlays"],
            *rec["dtb"]["opt_in_overlays_staged_only"],
            rec["dtb"]["reference_dts"],
        ):
            self.assertTrue((ROOT / rel).is_file(), f"Missing recorded asset: {rel}")

        ref_sha = hashlib.sha256((ROOT / rec["dtb"]["reference_dts"]).read_bytes()).hexdigest()
        self.assertEqual(ref_sha, rec["dtb"]["reference_dts_sha256"])

    def test_mahua_adapt_host_only_usb_option(self):
        mahua = runpy.run_path(str(ROOT / "scripts/mahua.py"))
        raw = (ROOT / "hardware/glymur-lenovo-yoga-slim7x.dts").read_text()
        default_dts = mahua["adapt"](raw)
        self.assertNotIn("/delete-property/ usb-role-switch;", default_dts)
        host_dts = mahua["adapt"](raw, host_only_usb=True)
        for usb in ("&usb_0", "&usb_1", "&usb_2"):
            self.assertIn(f'{usb} {{ /delete-property/ usb-role-switch; dr_mode = "host"; }};', host_dts)

    def test_v21_hardware_boot_doc_present_and_lf(self):
        doc = ROOT / "docs/results/v21-hardware-boot.md"
        raw = doc.read_bytes()
        self.assertNotIn(b"\r\n", raw)
        text = raw.decode("utf-8")
        self.assertIn("914dda75e0721fea73b0cb12b45ddd8d98c70801605c6ccf25e97483525146e2", text)
        self.assertIn("b48f6f224882ae94e6549eae4cbb35a1458669b410c45b71e336b509aae9f42e", text)
        self.assertIn("PPM init succeeded after 3 attempts", text)


if __name__ == "__main__":
    unittest.main()
