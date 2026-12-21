#!/usr/bin/env python3
"""Build a regular USB image with mtools, or verify it without mounting it."""

from hashlib import sha256
import mmap
import os
import re
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib


v1 = runpy.run_path(str(Path(__file__).with_name("verify-iso")))
require, u32 = v1["require"], v1["u32"]
NAMES = ("EFI/BOOT/BOOTAA64.EFI", "SGL.EFI", "YOGA.DTB", "INITRD.GZ")
START = 2048
OFFSET = START * 512


def check_loader(data):
    require(data[:2] == b"MZ" and data[56:60] != b"ARM\x64", "expected separate EFI loader")
    pe = u32(data, 60)
    require(data[pe:pe+6] == b"PE\0\0\x64\xaa" and data[pe+24:pe+26] == b"\x0b\x02"
            and data[pe+92:pe+94] == b"\x0a\x00", "loader is not an ARM64 PE32+ EFI application")
    entry = u32(data, pe + 40)
    sections, optional = struct.unpack_from("<H12xH", data, pe + 6)
    for i in range(sections):
        section = pe + 24 + optional + 40 * i
        rva, size, raw = struct.unpack_from("<III", data, section + 12)
        if (rva <= entry < rva + size and raw + size <= len(data)
                and u32(data, section + 36) & 0x20000000):
            return
    raise ValueError("loader entry point outside executable sections")


def check_mahua(data):
    require(b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0" in data, "missing 83QR Mahua compatible")
    # Kbuild-style DTB without a symbol table. The builder also checks paths
    # and reserved GPIOs using fdtget before this independent readback.
    cpus = re.findall(rb"\x00\x00\x00\x01cpu@([0-9a-f]+)\x00", data)
    expected = sorted((c << 16) + (i << 8) for c in range(2) for i in range(6))
    require(sorted(int(cpu, 16) for cpu in cpus) == expected, "expected two 6-core clusters")
    require(b"cluster2\0" not in data and b"pmcx0102-d0-thermal\0" not in data
            and b"pmh0104-i0-thermal\0" not in data and b"pmh0104-j0-thermal\0" not in data,
            "unexpected third cluster or associated thermal zones")


def verify(path, originals=(), mahua=False):
    require(path.is_file(), "expected a regular image file")
    with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as disk:
        start, count = struct.unpack_from("<II", disk, 454)
        require(disk[510:512] == b"\x55\xaa" and disk[450] == 0xef and start == START
                and not any(disk[462:510]) and not any(disk[512:OFFSET])
                and (start + count) * 512 == len(disk), "expected a single MBR ESP at LBA 2048")
        require(struct.unpack_from("<II", disk, OFFSET + 28) == (start, count),
                "FAT32 bounds disagree with MBR")
        read = v1["fat_reader"](disk, OFFSET, count)
        manifest = ""
        for i, name in enumerate(NAMES):
            data = read(name)
            if originals:
                require(data == originals[i].read_bytes(), f"mismatch in {name}")
            if i == 0:
                check_loader(data)
                if mahua:
                    require("SGL12-A".encode("utf-16le") in data, "wrong diagnostic loader")
            elif i == 1:
                v1["check_linux"](data)
                if mahua:
                    require("earlycon=efifb keep_bootcon".encode("utf-16le") in data,
                            "missing retained EFI boot console")
            elif i == 2:
                require(data[:4] == b"\xd0\x0d\xfe\xed" and
                        int.from_bytes(data[4:8], "big") == len(data), "bad DTB header")
                if mahua:
                    check_mahua(data)
                else:
                    require(b"lenovo,yoga-slim7x-gen11\0qcom,glymur\0" in data, "wrong Yoga DTB")
            else:
                v1["check_initrd"](data)
            manifest += f"{sha256(data).hexdigest()}  {name}\n"
        require(read("SHA256.TXT") == manifest.encode(), "payload checksum mismatch")
        print(manifest, end="")
        digest = sha256(disk).hexdigest()
        sidecar = Path(str(path) + ".sha256")
        if sidecar.exists():
            require(sidecar.is_file() and sidecar.read_text().split()[:1] == [digest],
                    "image checksum mismatch")
        return digest


def build(inputs, output, mahua=False):
    sidecar = Path(str(output) + ".sha256")
    require(all(p.is_file() and p.stat().st_size for p in inputs), "missing or empty input")
    require(not any(os.path.lexists(p) for p in (output, sidecar)), "output already exists")
    used = sum(p.stat().st_size for p in inputs)
    sectors = max(64, (used + used // 16 + OFFSET - 1) // OFFSET + 4) * START
    with tempfile.TemporaryDirectory() as tmp:
        image = Path(tmp) / "stage.img"
        manifest = Path(tmp) / "SHA256.TXT"
        files = dict(zip(NAMES, inputs))
        manifest.write_bytes("".join(f"{sha256(p.read_bytes()).hexdigest()}  {name}\n"
                                     for name, p in files.items()).encode())
        # UEFI 2.11 section 5.2.2 assigns MBR type EF to the system partition.
        with image.open("xb") as f:
            f.seek(440)
            f.write(os.urandom(4))
            f.seek(446)
            f.write(struct.pack("<B3sB3sII", 0, b"\x20\x21\x00", 0xef, b"\xfe\xff\xff",
                                START, sectors))
            f.seek(510)
            f.write(b"\x55\xaa")
            f.truncate(OFFSET + sectors * 512)
        volume = f"{image}@@{OFFSET}"
        subprocess.run(["mformat", "-i", volume, "-F", "-c", "1", "-d", "2", "-H", str(START),
                        "-T", str(sectors), "-v", "SGL83QR", "::"], check=True)
        for directory in ("::/EFI", "::/EFI/BOOT"):
            subprocess.run(["mmd", "-i", volume, directory], check=True)
        for name, source in {**files, "SHA256.TXT": manifest}.items():
            subprocess.run(["mcopy", "-i", volume, source, "::/" + name], check=True)
        digest = verify(image, inputs, mahua)
        # Exclusive creation also protects existing devices and symlinks.
        with image.open("rb") as src, output.open("xb") as dest:
            shutil.copyfileobj(src, dest, OFFSET)
        with sidecar.open("x", newline="\n") as f:
            f.write(f"{digest}  {output.name}\n")
        return digest


if __name__ == "__main__":
    try:
        mahua = sys.argv[1:2] == ["--mahua"]
        if mahua:
            del sys.argv[1]
        path = Path(sys.argv[-1])
        if len(sys.argv) == 3 and sys.argv[1] == "--verify":
            checksum = verify(path, mahua=mahua)
        elif len(sys.argv) == 6 and sys.argv[1] != "--verify":
            checksum = build([Path(p).absolute() for p in sys.argv[1:5]], path, mahua)
        else:
            sys.exit("usage: pack-v11.py [--mahua] {BOOTAA64.EFI Image DTB sgl.cpio.gz | --verify} OUTPUT.img")
        print(f"{checksum}  {path.name}")
    except (OSError, ValueError, EOFError, struct.error, zlib.error, subprocess.CalledProcessError) as e:
        sys.exit(f"pack-v11: {e}")
