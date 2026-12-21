"""Validate the v1.1 layout with an inert loader. Nothing here boots a machine."""

from hashlib import sha256
from pathlib import Path
import runpy
import shutil
import struct
import tempfile
import unittest


old = runpy.run_path(str(Path(__file__).with_name("test_iso.py")))
media = runpy.run_path(str(old["SCRIPTS"] / "pack-v11.py"))


def loader():
    data = bytearray(512)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, 64)
    struct.pack_into("<4sHH12xH2xH", data, 64, b"PE\0\0", 0xaa64, 1, 112, 0x20b)
    struct.pack_into("<I", data, 104, 4096)
    struct.pack_into("<H", data, 156, 10)
    struct.pack_into("<III12xI", data, 64 + 24 + 112 + 12, 4096, 256, 256, 0x20000000)
    return data


class RawMedia(unittest.TestCase):
    def test_mahua(self):
        check = media["check_mahua"]
        chip = b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0"
        cpus = [b"\0\0\0\1cpu@%x\0" % (c * 65536 + i * 256) for c in range(3) for i in range(6)]
        good = chip + b"".join(cpus[:12])
        check(good)
        for bad in (chip + b"".join(cpus), good + b"pmh0104-j0-thermal\0",
                    good.replace(b"mahua", b"glymur"), good.replace(cpus[11], cpus[10])):
            with self.assertRaises(ValueError):
                check(bad)

    def test_loader(self):
        data = loader()
        media["check_loader"](data)
        for offset in (68, 88, 156, 239):
            bad = data.copy()
            bad[offset] ^= 0x20
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                media["check_loader"](bad)

    def test_partition(self):
        files = old["payloads"]()
        disk = old["fixture"](files)
        base = 2048 * 512
        disk[:old["BASE"]] = bytes(base)
        del disk[base + old["SECTORS"] * 512:]
        disk[450] = 0xef
        disk[510:512] = b"\x55\xaa"
        for pos in (454, base + 28):
            struct.pack_into("<II", disk, pos, 2048, old["SECTORS"])
        # Preserve the old Linux chain as SGL.EFI. Add the loader in cluster 10.
        root = base + old["DATA"] - old["BASE"]
        struct.pack_into("<11sB14xHI", disk, root + 128, b"SGL     EFI", 32, 5, 1024)
        struct.pack_into("<HI", disk, root + 1024 + 26, 10, 512)
        for i in (0, 1):
            struct.pack_into("<I", disk, base + (32 + i * old["FAT_SECTORS"]) * 512 + 40, 0xfffffff)
        disk[root + 4096:root + 4608] = loader()
        sums = "".join(f"{sha256(blob).hexdigest()}  {name}\n" for blob, name in
                       zip([loader(), *files.values()], media["NAMES"])).encode()
        struct.pack_into("<I", disk, root + 96 + 28, len(sums))
        disk[root + 3072:root + 3072 + len(sums)] = sums
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "fixture.img"
            image.write_bytes(disk)
            self.assertEqual(media["verify"](image), sha256(disk).hexdigest())
            with image.open("r+b") as stream:
                stream.seek(450)
                stream.write(b"\xee")
            with self.assertRaisesRegex(ValueError, "MBR"):
                media["verify"](image)

    @unittest.skipUnless(all(shutil.which(t) for t in ("mformat", "mmd", "mcopy")), "needs mtools")
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            inputs = []
            for i, blob in enumerate([loader(), *old["payloads"]().values()]):
                path = Path(tmp) / str(i)
                path.write_bytes(blob)
                inputs.append(path)
            out = Path(tmp) / "raw test.img"
            self.assertEqual(media["build"](inputs, out), media["verify"](out))
            with self.assertRaisesRegex(ValueError, "already exists"):
                media["build"](inputs, out)


if __name__ == "__main__":
    unittest.main()
