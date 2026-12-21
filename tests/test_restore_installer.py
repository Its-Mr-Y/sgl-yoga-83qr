"""Tiny synthetic parts and a mocked optical builder, no images or devices needed."""

from hashlib import sha256
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import Mock, patch


api = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/restore-installer.py"))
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


if __name__ == "__main__":
    unittest.main()
