"""Check the v1.5 archive contract using small stand-in images."""
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import Mock, patch


SCRIPT = str(Path(__file__).resolve().parents[1] / "scripts/restore-installer.py")
api = runpy.run_path(SCRIPT, init_globals={"CANDIDATE": True})
IMG = "SGL-83QR-v1.5-Xfce-dual.img"
ISO = "SGL-83QR-v1.5-Xfce-dual.iso"
RAW, DISK = b"candidate image", b"candidate iso"
DOC = {
    "variant": "candidate",
    "base_img_sha256": "675147098a0c143b6245ced9e7587a6e3db511cdcc91c4ed78c698ae6cde7e83",
    "rootfs_sha256": "591362e390963b7a2002e262f0b9611dcdad5c7f6eefce9f2f06e52a243be6ac",
    "tests": {"payload-comparison": "pass", "installer-archive": "pass", "media-readback": "pass"},
    "sha256": {IMG: sha256(RAW).hexdigest(), ISO: sha256(DISK).hexdigest()},
}


class CandidateRestore(unittest.TestCase):
    def test_reject_mislabelled_initramfs(self):
        append = runpy.run_path(str(Path(SCRIPT).with_name("installer-archive.py")))["append"]

        def archive(mode, script):
            out, entries = io.BytesIO(), {}
            append(out, entries, "init", 0o100755, script)
            append(out, entries, "install-mode", 0o100400, mode)
            append(out, entries, "TRAILER!!!", 0, b"")
            return gzip.compress(out.getvalue())

        marker = b"echo 'SGL-83QR: DUAL-READY'"
        iso = api["ISO"]
        iso["check_candidate"](archive(b"dual-yoga\n", marker))
        for invalid in (archive(b"yoga\n", marker), archive(b"vm\n", marker),
                        archive(b"dual-yoga\n", b"echo INSTALLER-READY"), b"corrupt"):
            read = lambda name: invalid if name == "INITRD.GZ" else b"test"
            with patch.dict(iso["v1"], fat_reader=Mock(return_value=read)):
                with self.assertRaises(ValueError):
                    iso["build"](b"", "candidate")

    def test_iso_identification(self):
        iso = api["ISO"]
        header = iso["iso9660"](70000, {}, "candidate")
        self.assertEqual(header[40:72].rstrip(), b"SGL_DUAL_15")
        self.assertIn(b"XFCE DUAL BOOT INSTALLER", header[574:702])
        info = iso["METADATA"]["candidate"][1]
        self.assertIn(b"v1.5", info)
        self.assertIn(b"128 GiB SGL partition", info)
        self.assertIn(b"preserve Windows", info)
        self.assertIn(b"No automatic repartitioning", info)
        self.assertIn(b"Wi-Fi and cellular are disabled", info)
        self.assertNotIn(b"whole-disk", info)
        self.assertEqual(len(set(iso["METADATA"].values())), len(iso["METADATA"]))

    def test_only_matching_profile_and_report(self):
        for profile in ("SSD_ONLY", "LIVE"):
            with self.assertRaises(ValueError):
                runpy.run_path(SCRIPT, init_globals={"CANDIDATE": True, profile: True})
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for report in ("live-results.json", "installer-results.json"):
                (folder / report).write_text(json.dumps(DOC))
            with self.assertRaises(ValueError):
                api["report"](folder)
            report = folder / "candidate-results.json"
            report.write_text(json.dumps({**DOC, "partition_gib": 128}))
            self.assertEqual(api["report"](folder), DOC["sha256"])
            for key in DOC:
                report.write_text(json.dumps({**DOC, key: "invalid"}))
                with self.subTest(key=key), self.assertRaises(ValueError):
                    api["report"](folder)
            for key in DOC["tests"]:
                report.write_text(json.dumps({**DOC, "tests": {**DOC["tests"], key: "fail"}}))
                with self.subTest(key=key), self.assertRaises(ValueError):
                    api["report"](folder)

    def test_split_and_restore(self):
        build = Mock(return_value=DISK)
        verify = Mock(return_value=DOC["sha256"][ISO])
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                api["restore"].__globals__, PART=8, ISO={"build": build, "verify": verify}):
            output = Path(tmp)
            folder = output / "artifacts"
            folder.mkdir()
            (folder / "candidate-results.json").write_text(json.dumps(DOC))
            source = folder / "source"
            source.write_bytes(RAW)
            api["split"](folder, source)
            self.assertEqual([p.name for p in api["parts"](folder)], [IMG + ".001", IMG + ".002"])
            for name, data in ((ISO, DISK), (IMG, RAW)):
                restored = api["restore"](folder, output, name == IMG)
                self.assertEqual(restored.name, name)
                self.assertEqual(restored.read_bytes(), data)
                build.assert_called_with(RAW, "candidate")
                verify.assert_called_with(DISK, RAW, "candidate")


if __name__ == "__main__":
    unittest.main()
