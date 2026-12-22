#!/usr/bin/env python3
"""Rebuild the v1.8 encrypted installer with only its installer program replaced.

Input: the v1.8 ISO, or a raw copy of a USB stick holding it. No build cache, mounts or
block-device writes. The loader, kernel, board, desktop and installed initramfs must match
docs/results/v18-build.json exactly, and are carried over unchanged.
"""
import argparse
import json
from pathlib import Path
import re
import runpy
import struct
import sys

HERE = Path(__file__).resolve().parent
archive = runpy.run_path(str(HERE / "luks-archive.py"))
cpio = runpy.run_path(str(HERE / "build-diag.py"))
base = cpio["ssd"]
check, sha, iso = base["check"], base["sha"], base["iso"]
LABEL = "SGL-83QR-v1.8.1-Xfce-LUKS2-ERASE-SSD"
PINS = {"EFI/BOOT/BOOTAA64.EFI": "BOOTAA64.EFI", "SGL.EFI": "Image", "YOGA.DTB": "YOGA.DTB",
        "INITRD.GZ": "installer.cpio.gz"}


def read_source(path):
    with path.open("rb") as stream:
        head = stream.read(17 * 2048)
        check(head[32768:32774] == b"\1CD001", "Not the v1.8 ISO or a raw copy of its USB stick")
        size = struct.unpack_from("<I", head, 32768 + 80)[0] * 2048
        check(0 < size < 4 * 1024**3, "Unexpected ISO size")
        stream.seek(0)
        data = stream.read(size)
    check(len(data) == size, "Truncated ISO")
    return data


def replace_init(data, program):
    entries = cpio["read_cpio"](data)
    found = [e for e in entries if e["name"] == "init"]
    check(len(found) == 1 and found[0]["nlink"] == 1, "Expected one installer program")
    found[0]["body"] = program
    result = cpio["write_cpio"](entries, [])
    before = {e["name"]: {**e, "body": sha(e["body"])} for e in entries}
    after = {e["name"]: {**e, "body": sha(e["body"])} for e in cpio["read_cpio"](result)}
    check(before == after, "Installer archive readback failed")
    return result


def build(source, output, revision):
    check(re.fullmatch("[a-f0-9]{40}", revision), "Expected a source commit")
    record = json.loads((HERE.parent / "docs/results/v18-build.json").read_text())["sha256"]
    files = iso["read_iso"](read_source(source))
    for name, key in PINS.items():
        check(sha(files[name]) == record[key], f"{name} is not the recorded v1.8 file")
    program = archive["compose"]()
    text = program.decode()
    check(re.search(r'resize2fs "\$target" \|\| return 1\n(?:\s*#.*\n)*\s*e2fsck -fp "\$target"', text),
          "The post-resize check is missing")
    output.mkdir(exist_ok=False)
    inputs = []
    for name in PINS:
        path = output / ("part-" + name.rsplit("/", 1)[-1])
        path.write_bytes(replace_init(files[name], program) if name == "INITRD.GZ" else files[name])
        inputs.append(path)
    image = output / (LABEL + ".img")
    iso["media"]["build"](inputs, image, mahua=True)
    raw = image.read_bytes()
    disk = iso["build"](raw, "luks")
    digest = iso["verify"](disk, raw, "luks")
    final = iso["read_iso"](disk)
    archive["check_media"](final)
    for name in PINS:
        if name != "INITRD.GZ":
            check(final[name] == files[name], "Unexpected change in " + name)
    check(base["save"](output / (LABEL + ".iso"), disk) == digest, "Bad ISO checksum")
    for path in (*inputs, image):
        path.unlink()
    for extra in output.glob("*.img.sha256"):
        extra.unlink()
    (output / "v181-results.json").write_text(json.dumps(dict(
        commit=revision, base="v1.8", sha256={LABEL + ".iso": digest, "init": sha(program),
        **{k: sha(v) for k, v in final.items() if k in PINS}},
        changed=["init in INITRD.GZ"], hardware="untested"), indent=2) + "\n")
    print(digest, output / (LABEL + ".iso"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    try:
        build(args.source, args.output, args.revision)
    except (ValueError, KeyError, OSError, EOFError) as exc:
        sys.exit(f"v1.8.1 build stopped: {exc}")
