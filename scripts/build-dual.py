#!/usr/bin/env python3
"""Build and read back the dual-boot media from an archived, regular v1.3.1 IMG.

All operations are on ordinary files. The separate EFI tree contains a boot-only
initrd. This tool never mounts, partitions, installs or changes boot variables.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import stat
import sys
import zlib


HERE = Path(__file__).resolve().parent
fat = runpy.run_path(str(HERE / "live-fat.py"))
base = fat["ssd"]
iso, media, check = (base[k] for k in ("iso", "media", "check"))
arc = runpy.run_path(str(HERE / "candidate-archive.py"))
live = runpy.run_path(str(HERE / "build-live.py"))
members = runpy.run_path(str(HERE / "live-ext4.py"))["members"]
NAME = "SGL-83QR-v1.5-Xfce-dual"
ROOT = live["ROOTFS"]
FILES = ("BOOTAA64.EFI", "SGL.EFI", "YOGA.DTB", "INITRD.GZ", "system.ext4")
SOURCE = ("build-dual.py", "candidate-archive.py", "dual-common", "dual-install",
          "dual-start", "live-fat.py", "make-v12-iso.py", "restore-installer.py")


def digest(data):
    return sha256(data).hexdigest()


def init(name):
    data = (HERE / "dual-common").read_bytes() + b"\n" + (HERE / name).read_bytes()
    check(data.startswith(b"#!/bin/sh\n") and b"\r" not in data, "Use an LF checkout")
    check(not any(s in data for s in (b"--wipe", b"mkfs", b"ERASE ", b"of=\"$disk\"",
          b"sgdisk", b"efibootmgr", b"/esp/", b"/dev/sda")), "Forbidden disk operation")
    if name == "dual-start":
        check(b"copy_desktop" not in data and b"of=" not in data, "Installer in boot helper")
    return data


def desktop(root):
    check(len(root) == 608174080 and digest(root) == ROOT, "Unexpected Xfce filesystem")
    found, count = {}, 0
    for path, mode, uid, gid, number, body in members(root):
        count += 1
        if path in live["REQUIRED"] | {live["TTY1"], "etc/shells"}:
            found[path] = body
            if path == live["TTY1"]:
                check(stat.S_ISLNK(mode) and live["session_file"](path, mode, body) is None,
                      "Unexpected getty link")
    check(count == 4920 and live["REQUIRED"] <= found.keys(), "Desktop inventory changed")
    check(b"/usr/bin/bash" in found["etc/shells"].splitlines() and
          b"/dev/root / ext4 defaults,rw 0 1" in found["etc/fstab"].splitlines() and
          b"session=/usr/bin/startxfce4" in found["etc/lxdm/lxdm.conf"].splitlines() and
          found["etc/systemd/system/display-manager.service"] == b"/usr/lib/systemd/system/lxdm.service"
          and found["etc/systemd/system/getty.target.wants/getty@tty2.service"] ==
          b"../../../../usr/lib/systemd/system/getty@.service", "Unexpected login settings")
    return count


def manifest(payload):
    return b"".join(f"{digest(payload['payload/'+name])}  {name}\n".encode() for name in FILES)


def assemble(raw):
    check(digest(raw) == live["RAW"], "Expected pinned PCIe5-only v1.3.1 IMG")
    boot = base["files"](raw)
    check(digest(boot["YOGA.DTB"]) == base["MODIFIED"], "Incorrect Yoga board")
    original = boot["INITRD.GZ"]
    fields = {"init", "install-mode", "fs-block-size", "payload/SHA256.TXT"}
    payload = arc["read"](original, fields | {"payload/" + n for n in FILES})
    check(payload["install-mode"] == b"yoga\n" and payload["fs-block-size"] == b"4096\n" and
          manifest(payload) == payload["payload/SHA256.TXT"], "Original payload mismatch")
    for path in ("EFI/BOOT/BOOTAA64.EFI", "SGL.EFI", "YOGA.DTB"):
        check(boot[path] == payload["payload/" + path.split("/")[-1]], "EFI mismatch")
    count = desktop(payload["payload/system.ext4"])
    print("Verified all", count, "desktop entries. Repacking both initramfs files.", flush=True)
    installed = arc["repack"](payload["payload/INITRD.GZ"], {"init": init("dual-start")})
    payload["payload/INITRD.GZ"] = installed
    changes = {"init": init("dual-install"), "install-mode": b"dual-yoga\n",
               "payload/INITRD.GZ": installed, "payload/SHA256.TXT": manifest(payload)}
    del payload["payload/system.ext4"]
    revised = arc["repack"](original, changes)
    check(arc["read"](revised, set(changes)) == changes, "Installer readback failed")
    check(arc["read"](installed, {"init"})["init"] == init("dual-start"), "Boot readback failed")
    image = fat["rebuild_installer"](raw, revised)
    check(base["files"](image)["INITRD.GZ"] == revised, "Incorrect FAT initrd")
    return image, count


def export_boot(image, folder):
    """Only stage files into a new directory. Never target the system ESP."""
    boot = base["files"](image)
    fields = {"install-mode", "payload/INITRD.GZ"}
    inner = arc["read"](boot["INITRD.GZ"], fields)
    check(inner["install-mode"] == b"dual-yoga\n" and
          arc["read"](inner["payload/INITRD.GZ"], {"init"})["init"] == init("dual-start"),
          "Wrong boot profile")
    tree = {"EFI/SGL83QR/BOOTAA64.EFI": boot["EFI/BOOT/BOOTAA64.EFI"],
            "INITRD.GZ": inner["payload/INITRD.GZ"], "SGL.EFI": boot["SGL.EFI"],
            "YOGA.DTB": boot["YOGA.DTB"]}
    folder.mkdir(exist_ok=False)
    for name, data in tree.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as f:
            f.write(data)
        check(path.read_bytes() == data, "Boot staging readback failed")
    return {name: digest(data) for name, data in tree.items()}


def build(source, output):
    check(not source.is_symlink() and source.is_file() and source.stat().st_size == 131072000,
          "Expected a regular v1.3.1 raw file")
    raw, count = assemble(source.read_bytes())
    output.mkdir(exist_ok=False)
    image, optical = [output / (NAME + ext) for ext in (".img", ".iso")]
    hashes = {image.name: base["save"](image, raw)}
    check(media["verify"](image, mahua=True) == hashes[image.name], "IMG failed")
    print("Checking GPT, ISO, FAT32 and EFI contents.", flush=True)
    disk = iso["build"](raw, "candidate")
    check(iso["verify"](disk, raw, "candidate") == digest(disk), "ISO verification failed")
    hashes[optical.name] = base["save"](optical, disk)
    boot = export_boot(raw, output / "internal-boot")
    data = dict(variant="candidate", profile="dual-yoga", base_img_sha256=live["RAW"],
                rootfs_sha256=ROOT, desktop_entries=count, sha256=hashes, internal_boot=boot,
                sources={p: digest((HERE / p).read_bytes()) for p in SOURCE},
                tests={"payload-comparison": "pass", "installer-archive": "pass",
                       "media-readback": "pass"}, zlib=zlib.ZLIB_RUNTIME_VERSION,
                hardware="not run by builder", emulation="separate rehearsal required")
    with (output / "candidate-results.json").open("xb") as report:
        report.write((json.dumps(data, indent=2) + "\n").encode())
    print(hashes[optical.name], optical, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        build(args.source, args.output)
    except (OSError, KeyError, EOFError, ValueError, zlib.error) as exc:
        sys.exit(f"Dual image build stopped: {exc}")
