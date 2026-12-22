#!/usr/bin/env python3
"""Recreate v1.3, v1.3.1 or v1.5 installer media or a v1.4 live ISO from IMG parts."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import struct
import sys


HERE = Path(__file__).resolve().parent
ISO = runpy.run_path(str(HERE / "make-v12-iso.py"))
SSD_ONLY = globals().get("SSD_ONLY", False)
LIVE = globals().get("LIVE", False)
CANDIDATE = globals().get("CANDIDATE", False)
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=HERE.parent / "artifacts",
                        help="directory containing the matching build report and raw parts")
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--ssd-only", action="store_true", default=SSD_ONLY,
                         help="use the v1.3.1 SSD-only image and report")
    profile.add_argument("--live", action="store_true", default=LIVE,
                         help="restore the v1.4 RAM-only Xfce desktop")
    profile.add_argument("--candidate", action="store_true", default=CANDIDATE,
                         help="restore the experimental v1.5 Xfce dual boot installer for a "
                              "separately prepared 128 GiB SGL partition")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--img", action="store_true", help="restore the raw IMG instead of the ISO")
    modes.add_argument("--split", type=Path, metavar="IMG", help="create parts from a verified IMG")
    args = parser.parse_args()
    SSD_ONLY = args.ssd_only
    LIVE = args.live
    CANDIDATE = args.candidate

if sum((SSD_ONLY, LIVE, CANDIDATE)) > 1:
    raise ValueError("Specify one image profile")
BASE_IMG_SHA256 = "d5beab20d75d29aa6232553a7fe562058872eee36289e32c051b024312668680"
REPORT = "installer-results.json"
INSTALLER = "ssd-only" if SSD_ONLY else True
IMAGE = "SGL-83QR-v1.3.1-Xfce-installer.img" if SSD_ONLY else "SGL-83QR-v1.3-Xfce-installer.img"
PART = 8 * 1024**2
TESTS = ({"dtb-diff": "pass", "payload-comparison": "pass", "media-readback": "pass"}
         if SSD_ONLY else {"vm-install-and-login": "pass", "efi": "pass"})
if LIVE or CANDIDATE:
    BASE_IMG_SHA256 = "675147098a0c143b6245ced9e7587a6e3db511cdcc91c4ed78c698ae6cde7e83"
if LIVE:
    INSTALLER = "live"
    REPORT = "live-results.json"
    IMAGE = "SGL-83QR-v1.4-Xfce-live.img"
    TESTS = {"disabled-pcie": "pass", "live-archive": "pass", "media-readback": "pass"}
if CANDIDATE:
    INSTALLER = "candidate"
    REPORT = "candidate-results.json"
    IMAGE = "SGL-83QR-v1.5-Xfce-dual.img"
    TESTS = {"payload-comparison": "pass", "installer-archive": "pass", "media-readback": "pass"}
OPTICAL = IMAGE[:-3] + "iso"


def require(ok, why):
    if not ok:
        raise ValueError(why)


def regular(path, limit):
    require(not path.is_symlink() and path.is_file(), f"Not a regular file: {path}")
    size = path.stat().st_size
    require(0 < size <= limit, f"Invalid size: {path}")
    return size


def report(folder):
    require(folder.is_dir() and not folder.is_symlink(), "Expected an artifacts directory")
    path = folder / REPORT
    regular(path, 1024**2)
    doc = json.loads(path.read_text(encoding="utf-8"))
    require(isinstance(doc, dict) and doc.get("tests") == TESTS, "Unexpected installer test results")
    if SSD_ONLY or LIVE or CANDIDATE:
        require(doc.get("variant") == INSTALLER, "Wrong image variant")
        require(doc.get("base_img_sha256") == BASE_IMG_SHA256, "Wrong base IMG checksum")
    if LIVE or CANDIDATE:
        require(doc.get("rootfs_sha256") ==
                "591362e390963b7a2002e262f0b9611dcdad5c7f6eefce9f2f06e52a243be6ac",
                "Wrong Xfce filesystem")
    hashes = doc.get("sha256")
    for name in (IMAGE, OPTICAL):
        require(isinstance(hashes, dict) and isinstance(hashes.get(name), str)
                and re.fullmatch("[0-9a-f]{64}", hashes[name]), f"Missing or invalid hash: {name}")
    return hashes


def parts(folder):
    return sorted(p for p in folder.iterdir() if p.name.startswith(IMAGE + ".")
                  and p.name != IMAGE + ".sha256")


def join(folder):
    files = parts(folder)
    require(1 <= len(files) <= 999, "Expected 1 to 999 IMG parts")
    for i, path in enumerate(files, 1):
        require(path.name == f"{IMAGE}.{i:03d}", f"Missing or unexpected IMG part at {i:03d}")
        require(regular(path, PART) == PART or i == len(files), f"Short part: {path.name}")
    raw = bytearray()
    for path in files:
        with path.open("rb") as stream:
            data = stream.read(PART + 1)
        require(0 < len(data) <= PART, f"Changed part: {path.name}")
        raw.extend(data)
    return raw


def checked_iso(raw, hashes):
    require(sha256(raw).hexdigest() == hashes[IMAGE], "IMG checksum mismatch")
    disk = ISO["build"](raw, INSTALLER)
    require(ISO["verify"](disk, raw, INSTALLER) == hashes[OPTICAL] == sha256(disk).hexdigest(),
            "ISO checksum mismatch")
    return disk


def split(folder, source):
    hashes = report(folder)
    require(not parts(folder), "IMG parts already exist")
    regular(source, PART * 999)
    raw = source.read_bytes()
    checked_iso(raw, hashes)
    for i, start in enumerate(range(0, len(raw), PART), 1):
        path = folder / f"{IMAGE}.{i:03d}"
        with path.open("xb") as stream:
            stream.write(raw[start:start+PART])
    print(f"Stored {i} raw IMG parts in {folder}")


def restore(folder, output, img=False):
    hashes = report(folder)
    path = output / (IMAGE if img else OPTICAL)
    sidecar = path.with_name(path.name + ".sha256")
    require(not any(os.path.lexists(p) for p in (path, sidecar)), "Output already exists")
    raw = join(folder)
    disk = checked_iso(raw, hashes)
    with path.open("xb") as stream:
        stream.write(raw if img else disk)
    digest = sha256()
    with path.open("rb") as stream:
        while block := stream.read(PART):
            digest.update(block)
    require(digest.hexdigest() == hashes[path.name], "Restored file readback mismatch")
    with sidecar.open("x", encoding="ascii", newline="\n") as stream:
        stream.write(f"{digest.hexdigest()}  {path.name}\n")
    print(digest.hexdigest(), path)
    return path


if __name__ == "__main__":
    try:
        if args.split:
            split(args.artifacts, args.split)
        else:
            restore(args.artifacts, Path.cwd(), args.img)
    except (OSError, ValueError, KeyError, IndexError, struct.error) as exc:
        sys.exit(f"Installer archive error: {exc}")
