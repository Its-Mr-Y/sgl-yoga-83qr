"""Exercise media packaging and verification. The tiny mock kernel cannot boot."""

import gzip
from hashlib import sha256
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import uuid
from zlib import crc32


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
CATALOG = 22 * 2048
BASE = 128 * 512
SECTORS = 131072
FAT_SECTORS = 1009
FAT = BASE + 32 * 512
DATA = FAT + 2 * FAT_SECTORS * 512


def cpio_entry(name, data):
    name = name.encode() + b"\0"
    fields = (0, 0o100755, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name), 0)
    record = b"070701" + b"".join(b"%08x" % n for n in fields) + name
    return record + bytes(-len(record) % 4) + data + bytes(-len(data) % 4)


def payloads():
    kernel = bytearray(1024)
    kernel[:2] = b"MZ"
    struct.pack_into("<4sI", kernel, 56, b"ARM\x64", 128)
    struct.pack_into("<4sH", kernel, 128, b"PE\0\0", 0xaa64)
    struct.pack_into("<H", kernel, 152, 0x20b)
    struct.pack_into("<I", kernel, 168, 512)
    struct.pack_into("<H", kernel, 220, 10)
    cmdline = "dtb=/YOGA.DTB initrd=/INITRD.GZ acpi=off rdinit=/init\0"
    # Linux v7.4 libstub/file.c builds a separate efi_char16_t array.
    kernel[256:256 + 2 * len(cmdline)] = cmdline.encode("utf-16le")
    kernel[512:512 + len(cmdline)] = cmdline.encode("ascii")
    dtb = bytearray(96)
    struct.pack_into(">II", dtb, 0, 0xd00dfeed, len(dtb))
    compatible = b"lenovo,yoga-slim7x-gen11\0qcom,glymur\0"
    dtb[40:40 + len(compatible)] = compatible
    archive = cpio_entry("./init", b"#!/bin/sh\n") + cpio_entry("TRAILER!!!", b"")
    return {"EFI/BOOT/BOOTAA64.EFI": kernel, "YOGA.DTB": dtb,
            "INITRD.GZ": gzip.compress(archive, mtime=0)}


def fixture(files):
    """Construct just the structures verify-iso consumes, independently of xorriso."""
    disk = bytearray(BASE + SECTORS * 512 + 64 * 512)
    last = len(disk) // 512 - 1
    disk[450] = 0xee
    disk[510:512] = b"\x55\xaa"
    table = bytearray(248 * 128)
    table[128:144] = uuid.UUID("c12a7328-f81f-11d2-ba4b-00a0c93ec93b").bytes_le
    struct.pack_into("<QQ", table, 160, BASE // 512, BASE // 512 + SECTORS - 1)
    for here, other, start in ((1, last, 2), (last, 1, last - 62)):
        hdr = bytearray(92)
        struct.pack_into("<8sII", hdr, 0, b"EFI PART", 65536, 92)
        struct.pack_into("<4Q", hdr, 24, here, other, 64, last - 63)
        struct.pack_into("<QIII", hdr, 72, start, 248, 128, crc32(table))
        struct.pack_into("<I", hdr, 16, crc32(hdr))
        disk[here * 512:here * 512 + 92] = hdr
        disk[start * 512:start * 512 + len(table)] = table

    disk[32768:32775] = b"\x01CD001\x01"
    record = b"\x00CD001\x01EL TORITO SPECIFICATION"
    disk[17 * 2048:17 * 2048 + len(record)] = record
    struct.pack_into("<I", disk, 17 * 2048 + 71, CATALOG // 2048)
    struct.pack_into("<HH", disk, CATALOG + 30, 0xaa55, 0x88)
    struct.pack_into("<H", disk, CATALOG, 0xef01)
    struct.pack_into("<H", disk, CATALOG + 28, -(0xaa55 + 0xef01) % 65536)
    struct.pack_into("<HI", disk, CATALOG + 38, 0, BASE // 2048)

    # Two FATs, 512-byte clusters and a fragmented two-cluster EFI image.
    struct.pack_into("<HBHB", disk, BASE + 11, 512, 1, 32, 2)
    struct.pack_into("<4I", disk, BASE + 32, SECTORS, FAT_SECTORS, 0, 2)
    disk[BASE + 510:BASE + 512] = b"\x55\xaa"
    for offset in (FAT, FAT + FAT_SECTORS * 512):
        for cluster in range(2, 10):
            struct.pack_into("<I", disk, offset + 4 * cluster, 9 if cluster == 5 else 0x0fffffff)

    def entry(parent, index, name, cluster, content=b""):
        pos = DATA + (parent - 2) * 512 + 32 * index
        struct.pack_into("<11sB14xHI", disk, pos, name, 0x20 if content else 0x10,
                         cluster, len(content))
        start = DATA + (cluster - 2) * 512
        disk[start:start + min(512, len(content))] = content[:512]

    kernel, dtb, initrd = files.values()
    manifest = "".join(f"{sha256(v).hexdigest()}  {k}\n" for k, v in files.items()).encode()
    entry(2, 0, b"EFI        ", 3)
    entry(3, 0, b"BOOT       ", 4)
    entry(4, 0, b"BOOTAA64EFI", 5, kernel)
    disk[DATA + 7 * 512:DATA + 8 * 512] = kernel[512:]
    entry(2, 1, b"YOGA    DTB", 6, dtb)
    entry(2, 2, b"INITRD  GZ ", 7, initrd)
    entry(2, 3, b"SHA256  TXT", 8, manifest)
    return disk


class MediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.iso = cls.root / "synthetic.iso"
        files = payloads()
        cls.inputs = []
        for name, content in files.items():
            path = cls.root / Path(name).name
            path.write_bytes(content)
            cls.inputs.append(path)
        disk = fixture(files)
        cls.iso.write_bytes(disk)
        cls.iso.with_suffix(".iso.sha256").write_text(f"{sha256(disk).hexdigest()}  synthetic.iso\n")

    def invoke(self, script, *args, error=None):
        result = subprocess.run([sys.executable, SCRIPTS / script, *args],
                                capture_output=True, text=True)
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_verify(self):
        self.invoke("verify-iso", self.iso)
        self.invoke("verify-iso", self.iso, *self.inputs)
        self.invoke("verify-iso", self.iso, *reversed(self.inputs), error="differs")

    def test_reject_corruption(self):
        kernel = DATA + 3 * 512
        for offset, expected in (
            (512 + 16, "GPT header CRC"),
            (self.iso.stat().st_size - 512 + 16, "GPT header CRC"),
            (CATALOG + 1, "UEFI-only"),
            (CATALOG + 40, "different boot images"),
            (FAT + 20, "FATs disagree"),
            (kernel + 132, "ARM64 PE32+"),
            (kernel + 256, "EFI stub lacks"),
            (DATA + 4 * 512 + 40, "Gen 11 Glymur"),
            (DATA + 6 * 512, "payload checksum mismatch"),
            (DATA + 8 * 512, "ISO checksum mismatch"),
        ):
            with self.subTest(offset=offset), self.iso.open("r+b") as stream:
                stream.seek(offset)
                original = stream.read(1)
                try:
                    stream.seek(offset)
                    stream.write(bytes([original[0] ^ 1]))
                    stream.flush()
                    self.invoke("verify-iso", self.iso, error=expected)
                finally:
                    stream.seek(offset)
                    stream.write(original)

    def test_refuse_overwriting_input(self):
        self.invoke("pack-iso", *self.inputs, self.inputs[0], error="Unsafe output path")

    @unittest.skipUnless(all(shutil.which(t) for t in ("xorriso", "mformat", "mmd", "mcopy")),
                         "Linux packaging tools unavailable")
    def test_round_trip(self):
        output = self.root / "actual layout.iso"
        self.invoke("pack-iso", *self.inputs, output)
        self.assertTrue(output.with_suffix(".iso.sha256").is_file())
        self.invoke("verify-iso", output, *self.inputs)


if __name__ == "__main__":
    unittest.main()
