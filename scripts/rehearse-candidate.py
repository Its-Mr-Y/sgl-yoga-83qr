#!/usr/bin/env python3
"""Rehearse the v1.5 dual-boot install and graphical login in two ARM64 VMs.

The only disk is a private file with a synthetic Windows GPT and sentinel
data. No physical disks, firmware, shares or network are attached. Both
guests use the previous build's virtual kernel. This cannot test Windows
boot, physical UEFI, real NVMe, the USB launcher or interactive credentials.
"""
from binascii import crc32
from hashlib import sha256
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
from uuid import UUID, uuid4


HERE = Path(__file__).resolve().parent
BUILD = Path.home() / "sgl-83qr-build"
VIRTUAL = BUILD / "out/installer-x77256zj/virtual-Image"
VIRTUAL_SHA = "0070147c0b7fb3f4b57d105d07fbf01b21e2a1d970df070bb5b7d265bdceb141"
YOGA_SHA = "94d4d2fb0b7f42994ad66e7e5e9f2f66e4d4a504082288592cb08fcd763f038b"
restore = runpy.run_path(str(HERE / "restore-installer.py"), init_globals={"CANDIDATE": True})
archive = runpy.run_path(str(HERE / "candidate-archive.py"))
files = runpy.run_path(str(HERE / "ssd-only.py"))["files"]
vm = runpy.run_path(str(HERE / "test-install-vm.py"))
require = vm["require"]
vm["MARKERS"]["install"] = (rb"SGL-83QR: INSTALLER-PID1\b", rb"SGL-83QR: INSTALLER-READY\b",
                            *vm["MARKERS"]["install"])
SECTOR = 512
SECTORS = 33554432
# Windows ESP, MSR, basic data, recovery and a blank SGL reservation.
# Entries use start and sector count. Windows can leave the GPT name empty.
LAYOUT = (
    ("c12a7328-f81f-11d2-ba4b-00a0c93ec93b", 2048, 524288),
    ("e3c9e316-0b5c-4db8-817d-f92df00215ae", 526336, 32768),
    ("ebd0a0a2-b9e5-4433-87c0-68b6b72699c7", 559104, 1048576),
    ("de94bba4-06d1-4d40-a16a-bfd50179d6ac", 1607680, 524288),
    ("b5228af3-2ce4-48f6-9bf0-ed53d14883c1", 2131968, 16777216),
)
START, LENGTH = (n * SECTOR for n in LAYOUT[-1][1:])


def create_disk(disk):
    """Write mirrored GPT structures to a new, exclusive sparse file."""
    require(SECTORS * SECTOR == vm["DISK_BYTES"], "Unexpected virtual geometry")
    last = SECTORS - 1
    mbr = bytearray(SECTOR)
    struct.pack_into("<B3sB3sII", mbr, 446, 0, b"\x00\x02\x00", 0xee, b"\xff"*3, 1, last)
    mbr[510:] = b"\x55\xaa"
    guid = uuid4().bytes_le
    table = bytearray(128 * 128)
    for i, (kind, start, count) in enumerate(LAYOUT):
        flags = 0x8000000000000001 if i == 3 else 0
        struct.pack_into("<16s16sQQQ", table, i * 128, UUID(kind).bytes_le,
                         uuid4().bytes_le, start, start + count - 1, flags)

    def header(lba, mirror, entries):
        h = bytearray(SECTOR)
        struct.pack_into("<8sIIIIQQQQ16sQIII", h, 0, b"EFI PART", 0x10000, 92, 0, 0,
                         lba, mirror, 34, last - 33, guid, entries, 128, 128, crc32(table))
        struct.pack_into("<I", h, 16, crc32(h[:92]))
        return h

    with disk.open("xb") as out:
        out.write(mbr)
        out.write(header(1, last, 2))
        out.write(table)
        for i, (_, start, count) in enumerate(LAYOUT[:4], 1):
            for lba in (start, start + count - 1):
                out.seek(lba * SECTOR)
                out.write(f"SGL VM sentinel p{i} sector {lba}".encode().ljust(SECTOR, b"."))
        out.seek((last - 32) * SECTOR)
        out.write(table)
        out.write(header(last, 1, last - 32))


def outside_hash(disk, identity):
    """Read every byte except p5, including holes, alignment gaps and both GPTs."""
    require(vm["disk_identity"](disk) == identity, "VM disk changed")
    digest = sha256()
    with disk.open("rb", buffering=0) as src:
        chunk = memoryview(bytearray(4 * 1024**2))
        for start, end in ((0, START), (START + LENGTH, vm["DISK_BYTES"])):
            src.seek(start)
            remaining = end - start
            while remaining:
                n = src.readinto(chunk[:remaining])
                require(n, "Truncated virtual disk")
                digest.update(chunk[:n])
                remaining -= n
    return digest.hexdigest()


def candidate(folder):
    hashes = restore["report"](folder)
    image = folder / restore["IMAGE"]
    require(restore["regular"](image, 131072000) == 131072000, "Wrong IMG size")
    raw = image.read_bytes()
    restore["checked_iso"](raw, hashes)
    fat = files(raw)
    require(sha256(fat["SGL.EFI"]).hexdigest() == YOGA_SHA, "Unexpected Yoga kernel")
    initrd = fat["INITRD.GZ"]
    data = archive["read"](initrd, {"install-mode", "payload/INITRD.GZ", "payload/SGL.EFI"})
    require(data["install-mode"] == b"dual-yoga\n" and data["payload/SGL.EFI"] == fat["SGL.EFI"],
            "Expected manual dual-boot installer and matching kernel")
    # The repacker compares all members after rewriting this single file.
    private = archive["repack"](initrd, {"install-mode": b"dual-vm\n"})
    return private, data["payload/INITRD.GZ"]


def run_guests(stage, kernel, private, installed, devices):
    archives = {"install": ("private.cpio.gz", private), "disk": ("installed.cpio.gz", installed)}
    disk = stage / vm["DISK"]
    create_disk(disk)
    identity = vm["disk_identity"](disk)
    print("Hashing all 8 GiB outside the VM reservation", flush=True)
    baseline = outside_hash(disk, identity)
    for mode, (name, body) in archives.items():
        initrd = stage / name
        with initrd.open("xb") as out:
            out.write(body)
        require(vm["sha"](initrd) == sha256(body).hexdigest(), "Private archive write failed")
        try:
            vm["boot"](stage, mode, kernel, initrd, devices)
        finally:
            require(outside_hash(disk, identity) == baseline, f"Bytes outside p5 changed during {mode}")
        print(f"PASS unchanged outside p5 after {mode} SHA-256 {baseline}", flush=True)


def main():
    require(sys.platform == "linux" and os.geteuid() != 0, "Use an unprivileged Linux account")
    require(BUILD.is_dir() and not BUILD.is_symlink(), "Missing WSL build directory")
    require(vm["sha"](VIRTUAL) == VIRTUAL_SHA, "Unexpected v1.3 virtual kernel")
    devices = vm["supported_devices"]()
    require("virtio-gpu-device" in devices, "QEMU needs virtio-gpu-device")
    print("Checking v1.5 and preparing an isolated VM archive", flush=True)
    private, installed = candidate(HERE.parent / "work/candidate")
    with tempfile.TemporaryDirectory(prefix="v15-vm-", dir=BUILD) as tmp:
        stage = Path(tmp)
        kernel = stage / "virtual-Image"
        shutil.copyfile(VIRTUAL, kernel)
        require(vm["sha"](kernel) == VIRTUAL_SHA, "Virtual kernel changed")
        run_guests(stage, kernel, private, installed, devices)
    print("PASS v1.5 dual-boot VM install, graphical login and preservation outside p5.")
    print("The firmware, hardware and actual Windows boot remain untested.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit(f"v1.5 VM rehearsal stopped: {exc}")
