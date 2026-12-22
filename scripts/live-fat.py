"""Repack the exact v1.3.1 ESP in memory for an SSD-inaccessible live boot."""
from hashlib import sha256
from pathlib import Path
import runpy
import struct


ssd = runpy.run_path(str(Path(__file__).with_name("ssd-only.py")))
check, media = ssd["check"], ssd["media"]
BASE = "675147098a0c143b6245ced9e7587a6e3db511cdcc91c4ed78c698ae6cde7e83"
BPS = 512
LAST = 0x0fffffff
TAIL = (b"YOGA    DTB", b"INITRD  GZ ", b"SHA256  TXT")


def digest(data):
    return sha256(data).hexdigest()


def live_board(dtb):
    media["check_mahua"](dtb)
    props = ssd["audit"]["nodes"](dtb)
    hosts = {name for name, node in props.items() if "linux,pci-domain" in node}
    check(ssd["SSD"] in hosts and all(props[name].get("status") == b"disabled\0"
          for name in hosts | {ssd["PHY"]}), "Live boot requires all PCIe hosts and SSD PHY disabled")


def rebuild(raw: bytes, dtb: bytes, initrd: bytes) -> bytearray:
    check(len(raw) == 131072000 and digest(raw) == BASE, "Expected the published v1.3.1 IMG")
    live_board(dtb)
    return _repack(raw, dtb, initrd)


def rebuild_installer(raw: bytes, initrd: bytes) -> bytearray:
    """The installer retains the exact PCIe5 board that enumerated the SSD."""
    check(len(raw) == 131072000 and digest(raw) == BASE, "Expected the published v1.3.1 IMG")
    dtb = ssd["files"](raw)["YOGA.DTB"]
    check(digest(dtb) == ssd["MODIFIED"], "Unexpected installer board")
    return _repack(raw, dtb, initrd)


def _repack(raw: bytes, dtb: bytes, initrd: bytes) -> bytearray:
    """Keep the two original EFI files and rebuild every allocation after them."""
    check(len(initrd) > 18 and initrd.startswith(b"\x1f\x8b\x08"), "Expected a gzip initramfs")
    base = media["OFFSET"]
    bps, spc, reserved, count = struct.unpack_from("<HBHB", raw, base + 11)
    sectors, length, _, root, info, backup = struct.unpack_from("<4I2H", raw, base + 32)
    check((bps, spc, count, root) == (BPS, 1, 2, 2) and base + sectors * BPS == len(raw),
          "Unexpected FAT32 geometry")
    data = reserved + count * length
    directory = base + data * BPS
    limit = sectors - data + 2
    # Root directory is in cluster 2. Its last three records start at slot 3.
    slots = [directory + 32*i for i in (3, 4, 5)]
    check(tuple(raw[p:p+11] for p in slots) == TAIL and raw[directory+192] == 0,
          "Unexpected FAT32 root directory")
    first = (struct.unpack_from("<H", raw, slots[0] + 20)[0] << 16 |
             struct.unpack_from("<H", raw, slots[0] + 26)[0])
    check(first == 54819 and limit * 4 <= length * BPS, "Unexpected tail allocation")
    wanted = ssd["files"](raw)
    wanted.update({"YOGA.DTB": dtb, "INITRD.GZ": initrd})
    manifest = "".join(f"{digest(wanted[name])}  {name}\n" for name in media["NAMES"]).encode()
    wanted["SHA256.TXT"] = manifest
    payloads = (dtb, initrd, manifest)
    sizes = [(len(blob) + BPS - 1) // BPS for blob in payloads]
    check(first + sum(sizes) <= limit, "Payload does not fit the ESP")

    disk = bytearray(raw)
    pos = directory + (first-2) * BPS
    disk[pos:] = bytes(len(disk)-pos)  # Do not leave any of the old installer behind.
    fat_start = base + reserved * BPS
    fat = disk[fat_start:fat_start + length * BPS]
    fat[4*first:] = bytes(len(fat)-4*first)
    cluster = first
    for slot, payload, size in zip(slots, payloads, sizes):
        struct.pack_into("<H", disk, slot+20, cluster >> 16)
        struct.pack_into("<HI", disk, slot+26, cluster & 0xffff, len(payload))
        disk[pos:pos+len(payload)] = payload
        end = cluster + size
        for current in range(cluster, end-1):
            struct.pack_into("<I", fat, 4*current, current+1)
        struct.pack_into("<I", fat, 4*(end-1), LAST)
        cluster, pos = end, pos + size * BPS
    for copy in range(count):
        start = fat_start + copy * len(fat)
        disk[start:start+len(fat)] = fat

    # All clusters before the new tail are allocated in this pinned image.
    used = sum(value != 0 for value, in struct.iter_unpack("<I", fat[8:limit*4]))
    check(used == cluster-2, "Unexpected free FAT holes")
    primary = base + info * BPS
    mirror = base + (backup + info) * BPS
    check(0 < info < backup < backup + info < reserved and
          raw[primary:primary+4] == b"RRaA" and raw[primary+484:primary+488] == b"rrAa"
          and raw[primary+508:primary+512] == b"\0\0\x55\xaa", "Invalid FSInfo")
    struct.pack_into("<II", disk, primary+488, limit-cluster, cluster if cluster < limit else 0xffffffff)
    disk[mirror:mirror+BPS] = disk[primary:primary+BPS]
    check(len(disk) == len(raw) and ssd["files"](disk) == wanted, "FAT readback mismatch")
    return disk
