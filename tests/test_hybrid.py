"""Host checks. With work/SGL-83QR-v1.2.img the tests also exercise real payloads."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
iso = runpy.run_path(str(ROOT / "scripts/make-v12-iso.py"))
raw = ROOT / "work/SGL-83QR-v1.2.img"


class Hybrid(unittest.TestCase):
    def test_installer_variants(self):
        # Exercise real GPT, catalog, ISO directories and labels with inert file bytes.
        raw_bytes = bytes(iso["OFFSET"] + 2048)
        with patch.dict(iso["v1"], fat_reader=lambda *_: lambda name: name.encode()), \
             patch.dict(iso["audit"], nodes=lambda data: {}, audit=lambda props: None), \
             redirect_stdout(io.StringIO()):
            for mode, label, expected in ((False, b"SGL_83QR_V12", iso["INFO"]),
                                          (True, b"SGL_INSTALL_13", iso["INSTALL_INFO"]),
                                          ("ssd-only", b"SGL_INSTALL_131", iso["SSD_INFO"])):
                disk = iso["build"](raw_bytes, installer=mode)
                self.assertEqual(disk[32768+40:32768+72], label.ljust(32))
                readme = iso["read_iso"](disk)["README.TXT"]
                self.assertEqual(readme, expected)
                self.assertEqual(iso["verify"](disk, raw_bytes, installer=mode), iso["sha"](disk))
                if mode == "ssd-only":
                    for text in (b"v1.3.1", b"SSD-only", b"WARNING", b"permanently erases"):
                        self.assertIn(text, readme)
                    with self.assertRaisesRegex(ValueError, "metadata"):
                        iso["verify"](disk, raw_bytes, True)
                    disk[32768+40:32768+72] = b"SGL_INSTALL_13".ljust(32)
                    with self.assertRaisesRegex(ValueError, "volume label"):
                        iso["verify"](disk, raw_bytes, mode)

    def test_metadata(self):
        cat = iso["boot_catalog"]()
        self.assertEqual(cat[0:2], b"\x01\xef")
        self.assertEqual(cat[30:34], b"\x55\xaa\x88\x00")
        self.assertEqual(int.from_bytes(cat[40:44], "little"), 512)
        self.assertEqual(len(iso["paths"](">")), len(iso["paths"]("<")))
        for name in (b"EFI", b"BOOT", b"BOOTAA64.EFI;1"):
            record = iso["directory_record"](name, 123, 1024, False)
            self.assertEqual(record[0], len(record))
            self.assertFalse(len(record) % 2)
            self.assertEqual(record[33:33 + record[32]], name)

    @unittest.skipUnless(raw.is_file(), "requires v1.2 build output")
    def test_image(self):
        with redirect_stdout(io.StringIO()), tempfile.TemporaryDirectory() as tmp:
            optical = raw.with_suffix(".iso")
            source = raw
            release = json.loads((ROOT / "docs/results/v12-build.json").read_text())
            if optical.is_file() and iso["sha"](optical.read_bytes()) == release["iso_sha256"]:
                # A local rebuild can differ from the IMG paired with the published ISO.
                preview = runpy.run_path(str(ROOT / "scripts/test-next.py"))
                source = preview["published_copy"](raw.parent, Path(tmp), raw.name,
                                                   release["usb_image_bytes"], release["sha256"][raw.name])
            original = source.read_bytes()
            iso["audit"]["main"](source)
            image = iso["build"](original)
            result = iso["verify"](image, original)
            if optical.is_file():
                self.assertEqual(result, iso["sha"](optical.read_bytes()))
            kernel = iso["read_iso"](image)["SGL.EFI"]
            positions = [512+16, len(image)-512+16, 24*2048+1, 1048576+512,
                         image.rfind(kernel)+64, 19*2048+5, 16*2048+80]
            for pos in positions:
                with self.subTest(offset=pos), self.assertRaises(ValueError):
                    altered = image[pos]
                    try:
                        image[pos] ^= 1
                        iso["verify"](image, original)
                    finally:
                        image[pos] = altered

    @unittest.skipUnless(raw.is_file(), "requires v1.2 build output")
    def test_hardware_rejections(self):
        disk = raw.read_bytes()
        read = iso["v1"]["fat_reader"](disk, iso["OFFSET"], (len(disk)-iso["OFFSET"])//512)
        audit = iso["audit"]
        props = audit["nodes"](read("YOGA.DTB"))
        shared = [props["/soc@0/geniqup@8c0000/" + n + "@880000"] for n in ("spi", "i2c")]
        for row in shared:
            row["status"] = b"okay\0"
        with self.assertRaisesRegex(ValueError, "multiple enabled"):
            audit["audit"](props)
        props["/cpus/cpu-map/cluster1/core5"]["cpu"] = b"\0" * 4
        with self.assertRaisesRegex(ValueError, "CPU map mismatch"):
            audit["audit"](props)


if __name__ == "__main__":
    unittest.main()
