"""Tiny synthetic parts and a mocked optical builder, no images or devices needed."""

from hashlib import sha256
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import Mock, patch


SCRIPT = str(Path(__file__).resolve().parents[1] / "scripts/restore-installer.py")
api = runpy.run_path(SCRIPT)
IMG, ISO = api["IMAGE"], api["OPTICAL"]
RAW = b"0123456789abcdefgh"
DISK = b"installer-iso:" + RAW


class Restore(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.folder = self.out / "artifacts"
        self.folder.mkdir()
        self.source = self.folder / "source"
        self.source.write_bytes(RAW)
        self.report = self.folder / "installer-results.json"
        self.doc = {"tests": {"efi": "pass", "vm-install-and-login": "pass"},
                    "sha256": {IMG: sha256(RAW).hexdigest(), ISO: sha256(DISK).hexdigest()}}
        self.report.write_text(json.dumps(self.doc))
        self.build = Mock(return_value=DISK)
        self.verify = Mock(return_value=sha256(DISK).hexdigest())
        self.assertEqual(api["PART"], 8388608)
        mocks = patch.dict(api["restore"].__globals__, PART=8,
                           ISO={"build": self.build, "verify": self.verify})
        mocks.start()
        self.addCleanup(mocks.stop)
        api["split"](self.folder, self.source)
        self.build.reset_mock()
        self.verify.reset_mock()

    def fail_restore(self, img=False):
        with self.assertRaises(ValueError):
            api["restore"](self.folder, self.out, img)
        self.assertEqual(list(self.out.iterdir()), [self.folder])

    def test_split_and_both_outputs(self):
        self.assertEqual([p.name for p in api["parts"](self.folder)],
                         [IMG + suffix for suffix in (".001", ".002", ".003")])
        self.assertEqual((self.folder / (IMG + ".003")).read_bytes(), RAW[16:])
        for name, data in ((ISO, DISK), (IMG, RAW)):
            output = api["restore"](self.folder, self.out, name == IMG)
            self.assertEqual(output.name, name)
            self.assertEqual(output.read_bytes(), data)
            self.assertEqual((self.out / (name + ".sha256")).read_bytes(),
                             f"{sha256(data).hexdigest()}  {name}\n".encode())
            self.build.assert_called_with(RAW, True)
            self.verify.assert_called_with(DISK, RAW, True)

    def test_invalid_parts(self):
        second = self.folder / (IMG + ".002")
        for data in (b"12345678", b"", b"123", b"123456789"):
            second.write_bytes(data)
            self.fail_restore()
        second.unlink()
        self.fail_restore()
        second.mkdir()
        self.fail_restore()
        self.build.assert_not_called()

    def test_reject_unexpected_suffix(self):
        for suffix in (".000", ".01", ".1000"):
            extra = self.folder / (IMG + suffix)
            extra.write_bytes(b"x")
            self.fail_restore()
            extra.unlink()

    def test_no_clobber(self):
        with self.assertRaises(ValueError):
            api["split"](self.folder, self.source)
        for name in (ISO, ISO + ".sha256"):
            path = self.out / name
            path.write_bytes(b"keep")
            with self.assertRaises(ValueError):
                api["restore"](self.folder, self.out)
            self.assertEqual(path.read_bytes(), b"keep")
            path.unlink()
            self.assertEqual(list(self.out.iterdir()), [self.folder])

    def test_require_both_tests_and_hashes(self):
        for field, mapping in self.doc.items():
            for key in mapping:
                for value in ("fail", "0" * 64, None):
                    entry = dict(mapping)
                    if value is None:
                        del entry[key]
                    else:
                        entry[key] = value
                    self.report.write_text(json.dumps({**self.doc, field: entry}))
                    self.fail_restore(img=True)

    def test_bad_iso_build_or_verification(self):
        self.verify.return_value = "0" * 64
        self.fail_restore()
        self.verify.return_value = sha256(DISK).hexdigest()
        self.build.return_value = DISK + b"bad"
        self.fail_restore()

    def test_ssd_only(self):
        ssd = runpy.run_path(SCRIPT, init_globals={"SSD_ONLY": True})
        image = "SGL-83QR-v1.3.1-Xfce-installer.img"
        optical = "SGL-83QR-v1.3.1-Xfce-installer.iso"
        self.assertEqual((ssd["IMAGE"], ssd["OPTICAL"]), (image, optical))
        tests = {"dtb-diff": "pass", "payload-comparison": "pass", "media-readback": "pass"}
        doc = {"variant": "ssd-only", "tests": tests,
               "base_img_sha256": "d5beab20d75d29aa6232553a7fe562058872eee36289e32c051b024312668680",
               "sha256": {image: sha256(RAW).hexdigest(), optical: sha256(DISK).hexdigest()}}
        self.report.write_text(json.dumps(doc))
        self.fail_restore()
        with patch.dict(ssd["restore"].__globals__, PART=8,
                        ISO={"build": self.build, "verify": self.verify}):
            ssd["split"](self.folder, self.source)
            for invalid in ({"variant": "other"}, {"base_img_sha256": "0" * 64},
                            {"tests": self.doc["tests"]}, {"tests": {**tests, "efi": "pass"}},
                            *({"tests": {**tests, key: "fail"}} for key in tests)):
                self.report.write_text(json.dumps({**doc, **invalid}))
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    ssd["restore"](self.folder, self.out)
            for missing in ("variant", "base_img_sha256", "tests"):
                self.report.write_text(json.dumps({k: v for k, v in doc.items() if k != missing}))
                with self.subTest(missing=missing), self.assertRaises(ValueError):
                    ssd["restore"](self.folder, self.out)
            self.assertEqual(list(self.out.iterdir()), [self.folder])
            self.report.write_text(json.dumps(doc))
            for name, data in ((optical, DISK), (image, RAW)):
                output = ssd["restore"](self.folder, self.out, name == image)
                self.assertEqual(output.name, name)
                self.assertEqual(output.read_bytes(), data)
                self.build.assert_called_with(RAW, "ssd-only")
                self.verify.assert_called_with(DISK, RAW, "ssd-only")


if __name__ == "__main__":
    unittest.main()
