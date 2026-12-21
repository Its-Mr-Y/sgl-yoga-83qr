#!/usr/bin/env python3
"""Model a future 83QR GPT layout from a saved inventory, entirely offline.

Expected util-linux inventory format:
    lsblk --json --bytes --tree --output NAME,TYPE,TRAN,SIZE,LOG-SEC,PHY-SEC,RM,HOTPLUG,RO,MOUNTPOINTS,FSTYPE,PTTYPE,PKNAME

Keep inventory files private. A snapshot can be stale or incomplete. It cannot
prove internal attachment, absence of data, or a safe time to install. The live
environment must separately establish hardware identity, recovery, and consent.
This program reads one regular file and emits a hypothetical layout to stdout.
"""

import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys

MIB = 1024**2
GIB = 1024**3
NVME = re.compile(r"nvme[0-9]+n[1-9][0-9]*")
MAX_INVENTORY = 4 * MIB


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON field")
        result[key] = value
    return result


def inventory(path):
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode) and 0 < before.st_size <= MAX_INVENTORY,
            "Expected a nonempty regular inventory file up to 4 MiB")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as stream:
        opened = os.fstat(stream.fileno())
        require(stat.S_ISREG(opened.st_mode) and os.path.samestat(before, opened),
                "Inventory changed before opening")
        data = stream.read(MAX_INVENTORY + 1)
        require(len(data) == before.st_size, "Inventory size changed")
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique_fields)


def walk(rows):
    require(isinstance(rows, list), "Malformed block device list")
    for row in rows:
        require(isinstance(row, dict) and isinstance(row.get("name"), str)
                and isinstance(row.get("type"), str) and "pkname" in row and "tran" in row,
                "Incomplete block device entry")
        yield row
        yield from walk(row.get("children", []))


def candidate(snapshot, target):
    require(isinstance(snapshot, dict) and "blockdevices" in snapshot,
            "Expected lsblk JSON with blockdevices")
    require(NVME.fullmatch(target), "Specify a whole NVMe namespace by name")
    top = snapshot["blockdevices"]
    rows = list(walk(top))
    drives = [r for r in rows if NVME.fullmatch(r["name"]) or
              (r["type"] == "disk" and r["tran"] == "nvme")]
    require(len(drives) == 1, "Expected exactly one NVMe disk in the inventory")
    disk = drives[0]
    require(any(r is disk for r in top) and disk["name"] == target
            and disk["type"] == "disk" and disk["tran"] == "nvme" and disk["pkname"] is None,
            "Target must match the sole top-level NVMe disk")
    for key in ("rm", "hotplug", "ro"):
        flag = disk.get(key)
        require(type(flag) in (bool, int) and flag == 0,
                "Removable, hotplug, read-only or unknown disk flags")
    require(disk.get("mountpoints") in ([], [None]), "Mounted, swap or unknown use")
    require(not disk.get("children") and not any(r["pkname"] == target
            or r["name"].startswith(target + "p") for r in rows),
            "Partitions or device holders present")
    require("fstype" in disk and disk["fstype"] is None and
            "pttype" in disk and disk["pttype"] is None,
            "Filesystem, partition table or unknown signature state")
    return disk


def plan(snapshot, target, rootfs_bytes, home_gib=0):
    disk = candidate(snapshot, target)
    size, sector, physical = (disk.get(k) for k in ("size", "log-sec", "phy-sec"))
    require(all(type(v) is int for v in (size, sector, physical, rootfs_bytes, home_gib)),
            "Expected integer byte and GiB counts")
    require(sector in (512, 4096) and physical in (512, 4096) and sector <= physical,
            "Unsupported sector geometry")
    require(0 < size < 2**64 and size % physical == 0, "Invalid disk capacity")
    require(rootfs_bytes > 0 and home_gib >= 0, "Invalid root image or home size")

    # UEFI 2.11 section 5.3. Reserve the primary header and protective MBR,
    # both 16 KiB partition arrays and the final backup header. Ends are exclusive
    # internally. Output uses GPT's inclusive last LBA.
    alignment = MIB // sector
    entries = 16384 // sector
    first = ((2 + entries + alignment - 1) // alignment) * alignment
    end = ((size // sector - entries - 1) // alignment) * alignment
    root = first + GIB // sector
    home = end - home_gib * (GIB // sector)
    require((home - root) * sector >= rootfs_bytes, "Insufficient space for root image")

    def part(role, fs, start, stop):
        return dict(role=role, filesystem=fs, first_lba=start, last_lba=stop - 1,
                    size_bytes=(stop - start) * sector)

    parts = [part("esp", "fat32", first, root), part("root", "ext4", root, home)]
    if home_gib:
        parts.append(part("home", "ext4", home, end))
    return dict(mode="offline-preview", warning="Snapshot only. No drive identity or write approval.",
                device=target, disk_bytes=size, logical_sector_bytes=sector,
                physical_sector_bytes=physical, table="gpt", partitions=parts)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("inventory", type=Path, help="Saved lsblk JSON regular file")
    parser.add_argument("--target", required=True, help="Expected namespace, e.g. nvme0n1")
    parser.add_argument("--rootfs-bytes", type=int, required=True,
                        help="Uncompressed ext4 image size in bytes, including filesystem overhead")
    parser.add_argument("--home-gib", type=int, default=0, help="Optional separate home partition")
    args = parser.parse_args()
    try:
        result = plan(inventory(args.inventory), args.target, args.rootfs_bytes, args.home_gib)
    except (OSError, RecursionError, UnicodeError, json.JSONDecodeError):
        sys.exit("No plan. Unable to read a complete UTF-8 JSON inventory.")
    except ValueError as exc:
        sys.exit(f"No plan. {exc}")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
