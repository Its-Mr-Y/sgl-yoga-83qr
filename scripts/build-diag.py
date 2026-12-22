#!/usr/bin/env python3
"""Build the v1.9 read-only SSD diagnostic from the archived v1.3.1 Yoga image.

Pure Python, no build cache, no mounts, no block devices. Runs on any host.
Keeps the v1.3.1 EFI loader, kernel and PCIe5 device tree that enumerated the SSD on the
Yoga. Replaces the installer with scripts/diag-init and removes every disk-writing tool.
"""
import argparse
import gzip
import io
import json
from pathlib import Path
import re
import runpy
import stat
import sys

HERE = Path(__file__).resolve().parent
ssd = runpy.run_path(str(HERE / "ssd-only.py"))
fat = runpy.run_path(str(HERE / "live-fat.py"))
check, sha, media = ssd["check"], ssd["sha"], ssd["media"]
RAW = "675147098a0c143b6245ced9e7587a6e3db511cdcc91c4ed78c698ae6cde7e83"
LABEL = "SGL-83QR-v1.9-SSD-read-diagnostic"
MARKER = "sgl-diag-v19"
INSTALLER = ("init", "install-mode", "fs-block-size", "payload")
# Anything that can write or repair a disk or filesystem. Their links go too.
WRITERS = re.compile(r"^(sfdisk|fdisk|cfdisk|sgdisk|parted|mkfs(\..*)?|mkdosfs|mkswap|mke2fs|"
                     r"e2fsck|fsck(\..*)?|dosfsck|resize2fs|tune2fs|shred|fstrim|wipefs|"
                     r"dosfslabel|fatlabel|hdparm|blkdiscard|losetup|swapon)(\.[a-z-]+)?$")


def read_cpio(data):
    entries = []
    with gzip.open(io.BytesIO(data), "rb") as stream:
        while True:
            header = stream.read(110)
            check(len(header) == 110 and header[:6] in (b"070701", b"070702"), "Expected newc")
            f = [int(header[6 + 8*i:14 + 8*i], 16) for i in range(13)]
            length = f[11]
            label = stream.read(length)
            stream.read(-(110 + length) % 4)
            body = stream.read(f[6])
            stream.read(-f[6] % 4)
            name = label[:-1].decode("ascii").removeprefix("./")
            check(label[-1:] == b"\0" and not name.startswith("/") and ".." not in name.split("/"),
                  "Unsafe path")
            if name == "TRAILER!!!":
                break
            entries.append(dict(name=name, ino=f[0], mode=f[1], uid=f[2], gid=f[3],
                                nlink=f[4], mtime=f[5], body=body, dev=(f[7], f[8]), rdev=(f[9], f[10])))
    return entries


def filtered(entries):
    def base(e):
        return e["name"].rsplit("/", 1)[-1]
    drop = {e["name"] for e in entries
            if e["name"] in INSTALLER or e["name"].startswith("payload/") or WRITERS.match(base(e))}
    # Whole hard-link groups, and symlinks that point at anything dropped.
    inodes = {e["ino"] for e in entries if e["name"] in drop and stat.S_ISREG(e["mode"]) and e["nlink"] > 1}
    for _ in range(4):
        targets = {d.rsplit("/", 1)[-1] for d in drop}
        for e in entries:
            if (stat.S_ISREG(e["mode"]) and e["nlink"] > 1 and e["ino"] in inodes) or \
               (stat.S_ISLNK(e["mode"]) and e["body"].decode().rsplit("/", 1)[-1] in targets):
                drop.add(e["name"])
    kept = [e for e in entries if e["name"] not in drop]
    names = {e["name"].rsplit("/", 1)[-1] for e in kept}
    for tool in ("dd.coreutils", "timeout.coreutils", "blockdev.util-linux", "busybox.nosuid",
                 "stat.coreutils", "od.coreutils"):
        check(tool in names, f"Diagnostic needs {tool}")
    check(not any(WRITERS.match(n) for n in names), "A disk writer survived filtering")
    return kept, sorted(drop)


def write_cpio(entries, extra):
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, filename="", mode="wb", mtime=0, compresslevel=6) as dest:
        def put(name, ino, mode, uid, gid, nlink, mtime, body, dev=(0, 0), rdev=(0, 0)):
            filename = name.encode("utf-8") + b"\0"
            fields = (ino, mode, uid, gid, nlink, mtime, len(body), *dev, *rdev, len(filename), 0)
            head = b"070701" + b"".join(b"%08x" % n for n in fields) + filename
            dest.write(head + bytes(-len(head) % 4) + body + bytes(-len(body) % 4))
        for e in entries:
            put(e["name"], e["ino"], e["mode"], e["uid"], e["gid"], e["nlink"], e["mtime"], e["body"],
                e["dev"], e["rdev"])
        for i, (name, mode, body) in enumerate(extra):
            put(name, 0x60000000 + i, mode, 0, 0, 1, 0, body)
        put("TRAILER!!!", 0, 0, 0, 0, 1, 0, b"")
        dest.write(bytes(-dest.tell() % 512))
    return out.getvalue()


def build(source, output, revision):
    check(re.fullmatch("[a-f0-9]{40}", revision), "Expected a source commit")
    check(source.is_file() and source.stat().st_size == 131072000, "Expected the v1.3.1 raw IMG")
    raw = source.read_bytes()
    check(sha(raw) == RAW, "Wrong base image")
    boot = ssd["files"](raw)
    check(sha(boot["YOGA.DTB"]) == ssd["MODIFIED"], "Expected the PCIe5-only v1.3.1 board")
    init = (HERE / "diag-init").read_bytes()
    check(init.startswith(b"#!/bin/sh\n") and b"--setrw" not in init and b"of=$dev" not in init,
          "Unexpected diagnostic program")
    kept, dropped = filtered(read_cpio(boot["INITRD.GZ"]))
    ram = write_cpio(kept, [("init", 0o100755, init), (MARKER, 0o100444, b"diag-v19\n")])
    again = {e["name"]: e for e in read_cpio(ram)}
    check(again["init"]["body"] == init and not any(n.startswith("payload") for n in again),
          "Diagnostic archive readback failed")
    disk = fat["rebuild_installer"](raw, ram)
    after = ssd["files"](disk)
    for path in media["NAMES"]:
        check(after[path] == (ram if path == "INITRD.GZ" else boot[path]), "Unexpected change in " + path)
    output.mkdir(exist_ok=False)
    img = output / (LABEL + ".img")
    digest = ssd["save"](img, disk)
    check(media["verify"](img, mahua=True) == digest, "Diagnostic IMG audit failed")
    (output / (img.name + ".sha256")).write_text(f"{digest}  {img.name}\n")
    report = dict(commit=revision, variant="ssd-read-diagnostic", base_img_sha256=RAW,
                  sha256={img.name: digest, **{k: sha(v) for k, v in after.items()}},
                  removed_from_initramfs=dropped, entries=len(again),
                  tests={"pcie5-board-unchanged": "pass", "no-disk-writers": "pass", "media-readback": "pass"},
                  hardware="untested", emulation="untested")
    (output / "diag-results.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(dropped)} installer and disk-writing entries removed, {len(again)} kept")
    print(digest, img)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    try:
        build(args.source, args.output, args.revision)
    except (ValueError, KeyError, OSError, EOFError) as exc:
        sys.exit(f"Diagnostic build stopped: {exc}")
