#!/usr/bin/env python3
"""Deterministic ARM64 hybrid ISO for the verified 83QR Mahua raw image.

The EFI system partition starts at 1 MiB in both media. Preserve the complete
FAT volume. Provide the same files on ISO9660 so an extracting USB writer also
gets the fallback loader, kernel, DTB, initramfs and payload manifest.
"""
import argparse
import hashlib
import io
import os
from pathlib import Path
import runpy
import stat
import struct
import sys
import uuid
import zlib

audit = runpy.run_path(str(Path(__file__).with_name("audit-v12.py")))
media = audit["media"]
check = media["require"]
v1 = media["v1"]
BLOCK = 2048
OFFSET = media["OFFSET"]
CATALOG = 24
DIRS = ("", "EFI", "EFI/BOOT")
PATHS = (*media["NAMES"], "SHA256.TXT")
INFO = (
    "Space Grade Linux | Lenovo 83QR | X2E-80-100 | ARM64 UEFI | Mahua\r\n"
    "Experimental RAM-only diagnostic. No installer or NVMe driver.\r\n"
    "Read the build record and recovery guidance before hardware use.\r\n"
    "The EFI system partition and ISO directory contain the same boot files.\r\n"
    "SHA256.TXT lists files relative to either root.\r\n"
).encode("ascii")


INSTALL_INFO = (
    "Space Grade Linux | 83QR Mahua | ARM64 UEFI | Xfce installer v1.3\r\n"
    "Whole-disk installation permanently erases Windows, WSL and recovery.\r\n"
    "Back up all data and verify independent recovery before confirming.\r\n"
    "Experimental, unencrypted. Boots to a confirmation menu.\r\n"
).encode("ascii")


SSD_INFO = (
    "Space Grade Linux | 83QR Mahua | ARM64 UEFI | Xfce installer v1.3.1\r\n"
    "SSD-only variant. Experimental, unencrypted and untested on hardware.\r\n"
    "WARNING: Confirming installation permanently erases the entire internal\r\n"
    "SSD, including Windows, WSL, personal files and recovery partitions.\r\n"
    "Back up all data and verify independent recovery before confirming.\r\n"
).encode("ascii")

LIVE_INFO = (
    "Space Grade Linux | 83QR Mahua | Xfce live desktop v1.4\r\n"
    "Temporary login in RAM. No installer. Changes vanish at shutdown.\r\n"
    "PCIe host nodes disabled in the live board description.\r\n"
).encode("ascii")

CANDIDATE_INFO = (
    "Space Grade Linux | 83QR Mahua | ARM64 UEFI | Xfce dual boot v1.5\r\n"
    "Experimental installer. Prepare a dedicated 128 GiB SGL partition\r\n"
    "separately. Confirming installation overwrites that partition.\r\n"
    "Designed to preserve Windows. No automatic repartitioning.\r\n"
    "Verify independent backups and recovery media before confirming.\r\n"
    "SGL is unencrypted. Wi-Fi and cellular are disabled.\r\n"
).encode("ascii")

WIFI_INFO = (
    "Space Grade Linux | 83QR Mahua | Xfce Wi-Fi live trial v1.6\r\n"
    "RAM only. No installer or NVMe driver. Changes vanish at shutdown.\r\n"
    "Only PCIe4 is enabled for the Qualcomm WCN7850 Wi-Fi adapter.\r\n"
).encode("ascii")
WIFI_INIT = Path(__file__).with_name("wifi-init")
WIFI_BOARD = "usr/lib/firmware/ath12k/WCN7850/hw2.0/board-2.bin"
# Pinned v1.3 loader and Mahua DTB with only PCIe5, PCIe6 and their PHYs disabled.
WIFI_LOADER_SHA = "2996321b1d2749a561e32b020c6efbb2e377347ab936c87c71a3f695edd70715"
WIFI_DTB_SHA = "ff6ac8d6b315a85c97341ec921985604cf5940ff8c5bb6b89be83a3330d976b4"

FULL_INFO = (
    "Space Grade Linux | 83QR Mahua | ARM64 UEFI | Xfce full installer v1.7\r\n"
    "WARNING. Installation erases every partition on the entire internal SSD.\r\n"
    "Windows, WSL and recovery will be lost. This is an unencrypted system.\r\n"
    "Experimental. Keep separate recovery media and verified backups.\r\n"
    "No automatic installation. Use P at the menu to shut down without writing.\r\n"
).encode("ascii")

LUKS_INFO = (
    "Space Grade Linux | Yoga 83QR | Xfce | LUKS2 installer v1.8\r\n"
    "T tests encryption in RAM with the internal SSD read-only.\r\n"
    "WARNING. Installation erases ALL partitions including Windows and recovery.\r\n"
    "Encrypted Linux root and home. Unencrypted EFI boot partition.\r\n"
    "A disk passphrase is required to boot. Keep recovery media off the Yoga.\r\n"
).encode("ascii")

METADATA = {
    "luks": (b"SGL_LUKS_18", LUKS_INFO),
    "full": (b"SGL_FULL_17", FULL_INFO),
    "wifi": (b"SGL_WIFI_16", WIFI_INFO),
    "candidate": (b"SGL_DUAL_15", CANDIDATE_INFO),
    "live": (b"SGL_XFCE_LIVE14", LIVE_INFO),
    False: (b"SGL_83QR_V12", INFO),
    True: (b"SGL_INSTALL_13", INSTALL_INFO),
    "ssd-only": (b"SGL_INSTALL_131", SSD_INFO),
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def both(fmt, number):
    return struct.pack("<" + fmt, number) + struct.pack(">" + fmt, number)


def blocks(n):
    return (n + BLOCK - 1) // BLOCK


def directory_record(name, lba, size, is_dir):
    record = bytearray(33 + len(name) + (len(name) % 2 == 0))
    record[0] = len(record)
    record[2:10] = both("I", lba)
    record[10:18] = both("I", size)
    record[18:25] = bytes([126, 12, 21, 0, 0, 0, 0])
    record[25] = 2 if is_dir else 0
    record[28:32] = both("H", 1)
    record[32] = len(name)
    record[33:33+len(name)] = name
    return record


def paths(endian):
    # One-based parent index, directories at blocks 21 through 23.
    data = bytearray()
    for i, name in enumerate((b"\0", b"EFI", b"BOOT")):
        data += struct.pack(endian+"BBIH", len(name), 0, 21+i, max(1, i))
        data += name + bytes(len(name) % 2)
    return data


def boot_catalog():
    cat = bytearray(BLOCK)
    cat[0:2] = b"\x01\xef"
    cat[4:28] = b"SGL 83QR ARM64".ljust(24)
    cat[30:32] = b"\x55\xaa"
    checksum = -sum(struct.unpack_from("<16H", cat)) & 0xffff
    struct.pack_into("<H", cat, 28, checksum)
    # UEFI 2.11 13.3.2.1 allows count 0/1 for a large EFI system partition.
    struct.pack_into("<BBHBBHI", cat, 32, 0x88, 0, 0, 0, 0, 1, OFFSET // BLOCK)
    return cat


def iso9660(end, extents, installer=False):
    area = bytearray(OFFSET - 16*BLOCK)

    def put(lba, data):
        pos = (lba - 16) * BLOCK
        check(0 <= pos and len(data) <= BLOCK and pos + len(data) <= len(area), "ISO overflow")
        area[pos:pos+len(data)] = data

    pvd = bytearray(BLOCK)
    pvd[:7] = b"\1CD001\1"
    pvd[8:40] = b"LINUX".ljust(32)
    pvd[40:72] = METADATA[installer][0].ljust(32)
    pvd[80:88] = both("I", end)
    pvd[120:132] = both("H", 1) + both("H", 1) + both("H", BLOCK)
    pvd[132:140] = both("I", len(paths("<")))
    struct.pack_into("<I", pvd, 140, 19)
    struct.pack_into(">I", pvd, 148, 20)
    pvd[156:190] = directory_record(b"\0", 21, BLOCK, True)
    pvd[190:813] = b" " * 623
    title = b"SPACE GRADE LINUX 83QR XFCE INSTALLER" if installer else b"SPACE GRADE LINUX 83QR RAM DIAGNOSTIC"
    if installer == "live":
        title = b"SPACE GRADE LINUX 83QR XFCE LIVE DESKTOP"
    if installer == "candidate":
        title = b"SPACE GRADE LINUX 83QR XFCE DUAL BOOT INSTALLER"
    if installer == "wifi":
        title = b"SPACE GRADE LINUX 83QR XFCE WIFI LIVE TRIAL"
    if installer == "full":
        title = b"SPACE GRADE LINUX 83QR XFCE FULL DISK INSTALLER"
    if installer == "luks":
        title = b"SPACE GRADE LINUX 83QR XFCE LUKS2 INSTALLER"
    pvd[574:702] = title.ljust(128)
    pvd[813:847] = b"2026122100000000\0" * 2
    pvd[847:881] = b"0000000000000000\0" * 2
    pvd[881] = 1
    put(16, pvd)
    boot = bytearray(BLOCK)
    boot[:39] = b"\0CD001\1" + b"EL TORITO SPECIFICATION".ljust(32, b"\0")
    struct.pack_into("<I", boot, 71, CATALOG)
    put(17, boot)
    put(18, b"\xffCD001\1")
    put(19, paths("<"))
    put(20, paths(">"))
    for i, parent in enumerate(DIRS):
        records = directory_record(b"\0", 21+i, BLOCK, True)
        records += directory_record(b"\1", 21+max(0, i-1), BLOCK, True)
        items = [(d, 21+j, BLOCK, True) for j, d in enumerate(DIRS) if d]
        items += [(f, lba, size, False) for f, (lba, size) in extents.items()]
        for path, lba, size, is_dir in sorted(items):
            directory, _, name = path.rpartition("/")
            if parent == directory:
                label = (name if is_dir else name+";1").encode("ascii")
                records += directory_record(label, lba, size, is_dir)
        put(21+i, records)
    put(CATALOG, boot_catalog())
    return area


def table(disk, image_size, identity):
    last = len(disk)//512 - 1
    first, stop = OFFSET//512, image_size//512 - 1
    check(first >= 34 and stop <= last - 33, "ESP out of bounds")
    # Protective MBR and two identical GPT entry arrays.
    struct.pack_into("<B3sB3sII", disk, 446, 0, b"\0\2\0", 0xee, b"\xff"*3, 1, last)
    disk[510:512] = b"\x55\xaa"
    gpt = bytearray(128 * 128)
    esp = uuid.UUID("c12a7328-f81f-11d2-ba4b-00a0c93ec93b")
    uid = uuid.uuid5(uuid.NAMESPACE_OID, "sgl-83qr-" + identity)
    struct.pack_into("<16s16sQQQ72s", gpt, 0, esp.bytes_le, uuid.uuid5(uid, "efi").bytes_le,
                     first, stop, 0, "SGL 83QR EFI".encode("utf-16le"))
    for here, other, start in ((1, last, 2), (last, 1, last-32)):
        header = bytearray(92)
        struct.pack_into("<8sIIIIQQQQ16sQIII", header, 0, b"EFI PART", 0x10000, 92, 0, 0,
                         here, other, 34, last-33, uid.bytes_le, start, 128, 128, zlib.crc32(gpt))
        struct.pack_into("<I", header, 16, zlib.crc32(header))
        disk[here*512:here*512+92] = header
        disk[start*512:start*512+len(gpt)] = gpt


def read_iso(disk):
    """Walk the ISO root and two nested directories, checking both byte orders."""
    pvd = disk[16*BLOCK:17*BLOCK]
    check(pvd[80:88] == both("I", len(disk)//BLOCK) and pvd[128:132] == both("H", BLOCK),
          "invalid PVD size")
    check(disk[18*BLOCK:18*BLOCK+7] == b"\xffCD001\1", "missing ISO terminator")
    for lba, endian in [(19, "<"), (20, ">")]:
        data = paths(endian)
        check(disk[lba*BLOCK:lba*BLOCK+len(data)] == data, "invalid path table")
    contents = {}
    pending = [("", struct.unpack_from("<I", pvd, 158)[0])]
    visited = set()
    while pending:
        parent, lba = pending.pop()
        check(parent in DIRS and parent not in visited and lba == 21+DIRS.index(parent), "bad ISO path")
        visited.add(parent)
        pos, end = lba*BLOCK, (lba+1)*BLOCK
        while pos < end and disk[pos]:
            n = disk[pos]
            check(34 <= n <= end-pos, "bad directory record")
            rec = disk[pos:pos+n]
            pos += n
            dest, size = struct.unpack_from("<I", rec, 2)[0], struct.unpack_from("<I", rec, 10)[0]
            check(rec[2:18] == both("I", dest)+both("I", size), "ISO byte order mismatch")
            label = rec[33:33+rec[32]]
            if label in (b"\0", b"\1"):
                continue
            name = (parent+"/" if parent else "") + label.decode("ascii").removesuffix(";1")
            if rec[25] & 2:
                pending.append((name, dest))
            else:
                check(name not in contents and dest*BLOCK+size <= len(disk), "bad ISO extent")
                contents[name] = disk[dest*BLOCK:dest*BLOCK+size]
    check(visited == set(DIRS), "missing boot directory")
    return contents


def check_candidate(initrd):
    """Prevent attaching the dual boot label to an older whole-disk payload."""
    archive = runpy.run_path(str(Path(__file__).with_name("candidate-archive.py")))
    try:
        parts = archive["read"](initrd, {"install-mode", "init"})
    except (EOFError, OSError, zlib.error) as exc:
        raise ValueError("invalid candidate initramfs") from exc
    check(parts["install-mode"] == b"dual-yoga\n" and b"SGL-83QR: DUAL-READY" in parts["init"],
          "expected a v1.5 dual boot installer initramfs")


def check_wifi_archive(initrd):
    """Ensure the live PID 1, networking tools and early firmware are packaged."""
    archive = runpy.run_path(str(Path(__file__).with_name("installer-archive.py")))
    try:
        records = archive["scan"](io.BytesIO(initrd))
    except (EOFError, OSError, zlib.error) as exc:
        raise ValueError("invalid Wi-Fi initramfs") from exc
    forbidden = {"payload", "install-mode", "fs-block-size", "boot-disk", "system.ext4"}
    check(not any(name.removeprefix("live-root/").partition("/")[0] in forbidden
                  for name in records), "installer payload in Wi-Fi live archive")
    executables = ("init", "live-root/usr/bin/nmcli", "live-root/usr/bin/sgl-wifi")
    for name in (*executables, WIFI_BOARD, "live-root/" + WIFI_BOARD):
        check(name in records, f"missing Wi-Fi member {name}")
        head = records[name][0]
        mode = int(head[14:22], 16)
        check(stat.S_ISREG(mode) and int(head[54:62], 16) > 0 and
              (name not in executables or mode & 0o111), f"invalid Wi-Fi member {name}")
    check(records["init"][1] == sha(WIFI_INIT.read_bytes()), "unexpected Wi-Fi live PID 1")
    check(records[WIFI_BOARD][1] == records["live-root/" + WIFI_BOARD][1],
          "Wi-Fi board data differs across roots")


def check_wifi(files):
    """Gate both ISO creation and readback on the storage-disabled trial."""
    manifest = "".join(f"{sha(files[name])}  {name}\n" for name in media["NAMES"])
    check(files["SHA256.TXT"] == manifest.encode(), "Wi-Fi manifest mismatch")
    check(sha(files["EFI/BOOT/BOOTAA64.EFI"]) == WIFI_LOADER_SHA, "unexpected Mahua EFI loader")
    check(sha(files["YOGA.DTB"]) == WIFI_DTB_SHA, "expected the PCIe4-only Mahua DTB")
    nodes = audit["nodes"](files["YOGA.DTB"])
    active = {path for path, node in nodes.items() if "linux,pci-domain" in node
              and node.get("status", b"okay\0") in (b"okay\0", b"ok\0")}
    host = "/soc@0/pcie@1bf0000"
    check(active == {host} and nodes[host]["linux,pci-domain"] == struct.pack(">I", 4)
          and nodes[host + "/pcie@0/wifi@0"]["compatible"] == b"pci17cb,1107\0"
          and nodes["/soc@0/phy@1bf6000"]["status"] == b"okay\0", "incorrect PCIe4 Wi-Fi path")
    wifi = runpy.run_path(str(Path(__file__).with_name("wifi-kernel.py")))
    kernel = files["SGL.EFI"]
    v1["check_linux"](kernel)
    check((wifi["CMD"] + "\0").encode("utf-16le") in kernel, "unexpected Wi-Fi EFI command line")
    wifi["validate"](wifi["embedded_config"](kernel).decode())
    check_wifi_archive(files["INITRD.GZ"])


def check_full(files):
    """Reject relabelled or mixed installers, including the unattended VM version."""
    manifest = "".join(f"{sha(files[name])}  {name}\n" for name in media["NAMES"])
    check(files["SHA256.TXT"] == manifest.encode(), "Whole disk media manifest mismatch")
    here = Path(__file__).resolve().parent
    full = runpy.run_path(str(here / "full-kernel.py"))
    check(sha(files["YOGA.DTB"]) == full["DTB_SHA"], "Unexpected Wi-Fi and NVMe board")
    check(sha(files["EFI/BOOT/BOOTAA64.EFI"]) == WIFI_LOADER_SHA, "Unexpected EFI loader")
    kernel = files["SGL.EFI"]
    v1["check_linux"](kernel)
    wifi = runpy.run_path(str(here / "wifi-kernel.py"))
    full["validate"](wifi["embedded_config"](kernel).decode())
    check((wifi["CMD"] + "\0").encode("utf-16le") in kernel, "Unexpected full kernel command line")
    arc = runpy.run_path(str(here / "installer-archive.py"))
    entries = arc["scan"](io.BytesIO(files["INITRD.GZ"]))
    expected = {"init": (here / "installer-init").read_bytes(), "install-mode": b"yoga\n",
                "sgl-full-v17": b"full-v17\n", "fs-block-size": b"4096\n",
                "payload/SGL.EFI": kernel, "payload/YOGA.DTB": files["YOGA.DTB"],
                "payload/BOOTAA64.EFI": files["EFI/BOOT/BOOTAA64.EFI"]}
    names = ("BOOTAA64.EFI", "SGL.EFI", "YOGA.DTB", "INITRD.GZ", "system.ext4")
    check({k[8:] for k in entries if k.startswith("payload/")} == set(names) | {"SHA256.TXT"},
          "Unexpected whole disk payload")
    expected["payload/SHA256.TXT"] = "".join(
        f"{entries['payload/' + name][1]}  {name}\n" for name in names).encode()
    for key, data in expected.items():
        check(key in entries and entries[key][1] == sha(data), f"Wrong whole disk member {key}")
    for key in (*expected, "payload/system.ext4", "payload/INITRD.GZ", WIFI_BOARD):
        head = entries[key][0]
        check(stat.S_ISREG(int(head[14:22], 16)) and int(head[54:62], 16) > 0,
              f"Invalid whole disk member {key}")
    check(int(entries["init"][0][14:22], 16) & 0o111 and "live-root" not in entries,
          "Unexpected full installer entry point")


def verify(disk, raw, installer=False):
    base, sectors = v1["find_esp"](disk)
    check(base == OFFSET and base + sectors*512 == len(raw), "wrong ESP size")
    check(disk[base:len(raw)] == raw[OFFSET:], "USB and ISO EFI volumes differ")
    files = read_iso(disk)
    read = v1["fat_reader"](disk, base, sectors)
    check(set(files) == set(PATHS) | {"BOOT.CAT", "README.TXT"}, "unexpected ISO file list")
    expected, info = METADATA[installer]
    check(files["BOOT.CAT"] == boot_catalog() and files["README.TXT"] == info, "bad metadata")
    check(disk[16*BLOCK+40:16*BLOCK+72] == expected.ljust(32), "wrong ISO volume label")
    for path in PATHS:
        check(files[path] == read(path), f"ISO/FAT mismatch in {path}")
    if installer == "candidate":
        check_candidate(files["INITRD.GZ"])
    if installer == "wifi":
        check_wifi(files)
    if installer == "full":
        check_full(files)
    if installer == "luks":
        runpy.run_path(str(Path(__file__).with_name("luks-archive.py")))["check_media"](files)
    audit["audit"](audit["nodes"](files["YOGA.DTB"]))
    return sha(disk)


def build(raw, installer=False):
    read = v1["fat_reader"](raw, OFFSET, (len(raw)-OFFSET)//512)
    files = {n: read(n) for n in PATHS}
    if installer == "candidate":
        check_candidate(files["INITRD.GZ"])
    if installer == "wifi":
        check_wifi(files)
    if installer == "full":
        check_full(files)
    if installer == "luks":
        runpy.run_path(str(Path(__file__).with_name("luks-archive.py")))["check_media"](files)
    files["README.TXT"] = METADATA[installer][1]
    # Put the ISO file copies after the original ESP so the raw and optical
    # boot paths share the exact tested BPB, FAT chains, offsets and bytes.
    loc = blocks(len(raw))
    extents = {"BOOT.CAT": (CATALOG, BLOCK)}
    for path, data in sorted(files.items()):
        extents[path] = (loc, len(data))
        loc += blocks(len(data))
    total = (loc + 9 + 511) // 512 * 512
    disk = bytearray(total*BLOCK)
    table(disk, len(raw), sha(raw))
    disk[16*BLOCK:OFFSET] = iso9660(total, extents, installer)
    disk[OFFSET:len(raw)] = raw[OFFSET:]
    for name, payload in files.items():
        start = extents[name][0]*BLOCK
        disk[start:start+len(payload)] = payload
    return disk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument("--live", action="store_true")
    kind.add_argument("--wifi", action="store_true", help="verify and label the v1.6 RAM Wi-Fi trial")
    kind.add_argument("--full", action="store_true", help="v1.7 whole SSD installation, erases Windows")
    kind.add_argument("--luks", action="store_true", help="v1.8 LUKS2 installer with RAM test")
    kind.add_argument("--installer", action="store_true")
    kind.add_argument("--ssd-only", action="store_true", help="use v1.3.1 SSD-only installer metadata")
    kind.add_argument("--candidate", action="store_true",
                      help="use v1.5 Xfce dual boot metadata for a dedicated 128 GiB SGL partition")
    parser.add_argument("image", type=Path)
    parser.add_argument("iso", type=Path)
    args = parser.parse_args()
    if args.live:
        args.installer = "live"
    if args.wifi:
        args.installer = "wifi"
    if args.full:
        args.installer = "full"
    if args.luks:
        args.installer = "luks"
    if args.ssd_only:
        args.installer = "ssd-only"
    if args.candidate:
        args.installer = "candidate"
    path = args.iso
    sidecar = Path(str(path)+".sha256")
    expected = media["verify"](args.image, mahua=True)
    raw = args.image.read_bytes()
    check(sha(raw) == expected and len(raw) % BLOCK == 0, "input changed or unaligned")
    if not args.verify:
        check(not any(os.path.lexists(p) for p in (path, sidecar)), "output already exists")
        disk = build(raw, args.installer)
        digest = verify(disk, raw, args.installer)
        with path.open("xb") as f:
            f.write(disk)
        del disk
        with sidecar.open("x", newline="\n") as f:
            f.write(f"{digest}  {path.name}\n")
    check(path.is_file() and sidecar.is_file(), "expected image and checksum")
    digest = verify(path.read_bytes(), raw, args.installer)
    check(sidecar.read_text().split() == [digest, path.name], "ISO checksum mismatch")
    print(digest, path.name)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, IndexError, struct.error) as exc:
        sys.exit(f"ISO check stopped: {exc}")
