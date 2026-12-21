"""Exercise the installer layout in an exclusive scratch file, never a device.

The only disk model here is synthetic. No function accepts a target drive.
The disk is valid only for an ARM64 virt VM and is discarded after testing.
"""
import hashlib
from pathlib import Path
import runpy
import struct
import subprocess as sp
import uuid
import zlib

planner = runpy.run_path(str(Path(__file__).with_name("plan-install.py")))
MIB, GIB = planner["MIB"], planner["GIB"]
require = planner["require"]
TYPES = {"esp": uuid.UUID("c12a7328-f81f-11d2-ba4b-00a0c93ec93b"),
         "root": uuid.UUID("b921b045-1df0-41c3-af44-4c6f280d3fae")}


def synthetic(root_size, sector=512):
    """Minimal empty test disk with GPT reserve and room for the test payload."""
    capacity = GIB + ((root_size + MIB - 1) // MIB + 2) * MIB
    disk = {"name": "nvme0n1", "type": "disk", "tran": "nvme", "pkname": None,
            "size": capacity, "log-sec": sector, "phy-sec": 4096,
            "rm": False, "hotplug": False, "ro": False,
            "mountpoints": [None], "fstype": None, "pttype": None}
    return planner["plan"]({"blockdevices": [disk]}, disk["name"], root_size)


def metadata(layout):
    size = layout["logical_sector_bytes"]
    sectors = layout["disk_bytes"] // size
    count = 16384 // size
    parts = layout["partitions"]
    require([p["role"] for p in parts] == ["esp", "root"], "Expected ESP, root")
    entries = bytearray(16384)
    disk_id = uuid.uuid4()
    end = 1 + count
    for i, part in enumerate(parts):
        first, last = part["first_lba"], part["last_lba"]
        require(end < first <= last < sectors-1-count and
                (last-first+1)*size == part["size_bytes"], "Invalid GPT range")
        role = part["role"]
        struct.pack_into("<16s16sQQQ72s", entries, i * 128, TYPES[role].bytes_le,
                         uuid.uuid5(disk_id, role).bytes_le, first, last, 0,
                         ("SGL VM " + role).encode("utf-16le"))
        end = last
    mbr = bytearray(size)
    struct.pack_into("<B3sB3sII", mbr, 446, 0, b"\0\2\0", 0xee, b"\xff"*3,
                     1, min(0xffffffff, sectors-1))
    mbr[510:512] = b"\x55\xaa"
    chunks = {0: mbr}
    for here, other, table in ((1, sectors-1, 2), (sectors-1, 1, sectors-1-count)):
        header = bytearray(size)
        struct.pack_into("<8sIIIIQQQQ16sQIII", header, 0, b"EFI PART", 65536, 92,
                         0, 0, here, other, 2+count, sectors-2-count,
                         disk_id.bytes_le, table, 128, 128, zlib.crc32(entries))
        struct.pack_into("<I", header, 16, zlib.crc32(header[:92]))
        chunks[here*size] = header
        chunks[table*size] = entries
    return chunks


def audit(disk, layout):
    """Re-read both GPTs, validate CRCs and compare the partition byte ranges."""
    size = layout["logical_sector_bytes"]
    disk.seek(0, 2)
    require(disk.tell() == layout["disk_bytes"], "Capacity mismatch")
    last = disk.tell()//size - 1
    disk.seek(0)
    mbr = disk.read(size)
    require(mbr[450] == 0xee and mbr[510:512] == b"\x55\xaa", "Missing protective MBR")
    prior = None
    for here, other in ((1, last), (last, 1)):
        disk.seek(here * size)
        header = bytearray(disk.read(92))
        require(header[:8] == b"EFI PART", "GPT signature")
        saved, = struct.unpack_from("<I", header, 16)
        header[16:20] = bytes(4)
        require(zlib.crc32(header) == saved, "GPT checksum")
        require(struct.unpack_from("<QQ", header, 24) == (here, other), "Wrong GPT copy")
        base, num, stride, crc = struct.unpack_from("<QIII", header, 72)
        require(num == stride == 128 and base == (2 if here == 1 else last-16384//size),
                "Unexpected partition array")
        disk.seek(base*size)
        array = disk.read(16384)
        require(zlib.crc32(array) == crc and not any(array[256:]), "Partition array mismatch")
        comparison = (header[40:72], array)
        require(prior is None or prior == comparison, "Inconsistent GPTs")
        prior = comparison
        for i, part in enumerate(layout["partitions"]):
            entry = array[i*128:(i+1)*128]
            require(entry[:16] == TYPES[part["role"]].bytes_le, "Wrong partition type")
            require(struct.unpack_from("<QQ", entry, 32) ==
                    (part["first_lba"], part["last_lba"]), "Wrong partition size")


def copy_and_verify(disk, source, part):
    """Copy a known regular build output to an already-created scratch file."""
    require(source.is_file() and not source.is_symlink(), "Regular payload required")
    offset = part["first_lba"] * 512
    length = source.stat().st_size
    require(0 < length <= part["size_bytes"], "Payload does not fit")
    expected, actual = hashlib.sha256(), hashlib.sha256()
    disk.seek(offset)
    with source.open("rb") as f:
        remaining = length
        while remaining:
            chunk = f.read(min(MIB, remaining))
            require(chunk, "Truncated input")
            disk.write(chunk)
            expected.update(chunk)
            remaining -= len(chunk)
    disk.seek(offset)
    while length:
        chunk = disk.read(min(MIB, length))
        require(chunk, "Truncated disk")
        actual.update(chunk)
        length -= len(chunk)
    require(expected.digest() == actual.digest(), "Readback mismatch")


def assemble(directory, kernel, root):
    """Caller supplies a private temporary directory and two build outputs."""
    require(kernel.is_file() and root.is_file() and not kernel.is_symlink()
            and not root.is_symlink(), "Expected two build outputs")
    layout = synthetic(root.stat().st_size)
    esp, system = layout["partitions"]
    fat = directory / "vm-esp.fat"
    with fat.open("xb") as stream:
        stream.truncate(esp["size_bytes"])
    p = ["-i", "vm-esp.fat"]
    def run(*cmd):
        sp.run(cmd, cwd=directory, check=True)

    run("mformat", *p, "-F", "-c", "8", "-T", str(esp["size_bytes"]//512),
        "-H", str(esp["first_lba"]), "-v", "SGLVM", "::")
    run("mmd", *p, "::/EFI")
    run("mmd", *p, "::/EFI/BOOT")
    run("mcopy", *p, kernel, "::/EFI/BOOT/BOOTAA64.EFI")
    run("mcopy", *p, "::/EFI/BOOT/BOOTAA64.EFI", "readback.efi")
    require((directory / "readback.efi").read_bytes() == kernel.read_bytes(),
            "VM EFI kernel readback failed")

    target = directory / "simulation.raw"
    with target.open("x+b") as disk:
        disk.truncate(layout["disk_bytes"])
        for offset, data in metadata(layout).items():
            disk.seek(offset)
            disk.write(data)
        copy_and_verify(disk, fat, esp)
        copy_and_verify(disk, root, system)
        audit(disk, layout)
    return layout
