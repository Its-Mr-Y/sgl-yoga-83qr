"""Build the installed and early-boot Wi-Fi trees from matching Yocto outputs.

The Yocto ext4 carries the original permissions, links, owners and attributes.
Only a private regular-file copy is edited. No mounting or tar extraction.
"""
import gzip
import hashlib
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
wifi = runpy.run_path(str(HERE / "wifi-archive.py"))
fw = runpy.run_path(str(HERE / "wifi-firmware.py"))
arc = wifi["arc"]
read = runpy.run_path(str(HERE / "candidate-archive.py"))["read"]
check, sha = arc["require"], wifi["sha"]
WANT, UNIT, REGDB = (wifi[k] for k in ("WANT", "UNIT", "REGDB"))
RADIO = {wifi["FWDIR"] + fw["DIRECTORY"] + "/" + name for name in fw["FILES"]}
COMMAND = "usr/bin/sgl-wifi"
IMAGE = "sgl-yoga-wifi-yoga-83qr"


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").digest()


def deployment(work, tar, image_name=IMAGE):
    """Both unversioned names must refer to exactly one Yocto build."""
    arc["regular"](tar)
    files = []
    for suffix in (".tar.gz", ".ext4"):
        found = list((work / "build").glob(f"tmp*/deploy/images/yoga-83qr/{image_name}{suffix}"))
        check(len(found) == 1, f"Expected one deployed Wi-Fi {suffix} image")
        folder = found[0].parent
        path = found[0].resolve(strict=True)
        check(path.parent == folder and path.name.startswith(image_name) and path.name.endswith(suffix),
              "Unexpected deployment path")
        arc["regular"](path)
        files.append(path)
    deployed, image = files
    check(deployed.with_name(deployed.name[:-7] + ".ext4") == image,
          "Wi-Fi deployment names do not match. Rebuild both Yocto outputs.")
    check(digest(tar) == digest(deployed), "Wi-Fi deployment differs from verified wifi.tar.gz")
    size = image.stat().st_size
    check(4096 <= size <= 1536 * 1024**2 and size % 4096 == 0, "Unexpected desktop image size")
    with image.open("rb") as source:
        source.seek(1024)
        sb = source.read(1024)
    check(sb[56:58] == b"\x53\xef" and int.from_bytes(sb[24:28], "little") == 2
          and int.from_bytes(sb[4:8], "little") * 4096 == size, "Expected 4 KiB ext4 desktop")
    return image


def safe(name):
    # Reject debugfs command delimiters even for names obtained from the image.
    check(wifi["safe"](name) == name and re.fullmatch(r"[A-Za-z0-9_.@+/-]+", name),
          "Unsafe image path")
    return name


def plan(tree, firmware):
    """Keep the installed login and fstab. Never apply the diskless session changes."""
    check(set(firmware) == RADIO and all(firmware.values()), "Incomplete radio firmware")
    check(stat.S_ISLNK(tree["lib"][0]) and tree["lib"][3] == b"usr/lib", "Expected usrmerge")
    check(b"/dev/root / ext4 defaults,rw 0 1" in tree["etc/fstab"][3].splitlines()
          and b"session=/usr/bin/startxfce4" in tree["etc/lxdm/lxdm.conf"][3].splitlines(),
          "Expected the installed Xfce desktop")
    added = set()

    def add(name, mode, body):
        safe(name)
        check(name not in tree, f"Unexpected existing /{name}")
        tree[name] = (mode, 0, 0, body)
        added.add(name)

    if WANT not in tree:
        add(WANT, 0o120777, ("/" + UNIT).encode())
    check(stat.S_ISLNK(tree[WANT][0]) and wifi["resolve"](tree, WANT) == UNIT,
          "Wrong NetworkManager service link")
    for name, body in firmware.items():
        parts = safe(name).split("/")
        for end in range(3, len(parts)):
            parent = "/".join(parts[:end])
            if parent not in tree:
                add(parent, 0o40755, b"")
        add(name, 0o100644, body)
    helper = (HERE / "sgl-wifi").read_bytes()
    check(helper.startswith(b"#!/bin/sh\n") and b"\r" not in helper, "Use an LF checkout")
    add(COMMAND, 0o100755, helper)
    wifi["parents"](tree)
    early = {name: tree[wifi["resolve"](tree, name)][3] for name in REGDB | RADIO}
    check(all(early.values()), "Empty early firmware")
    critical = {"lib"} | added | wifi["REQUIRED"]
    for name in wifi["REQUIRED"]:
        critical.add(wifi["resolve"](tree, name))
    for name in tuple(critical):
        parts = safe(name).split("/")
        critical.update("/".join(parts[:end]) for end in range(1, len(parts)))
    return added, {name: tree[name] for name in sorted(critical)}, early


def debug(image, request, *, write=False):
    """debugfs sometimes returns success with a failed request on stderr."""
    arc["regular"](image)
    check(image.stat().st_nlink == 1, "Expected private desktop copy")
    opts = ["-w", "-f", "-"] if write else ["-R", request]
    result = subprocess.run(["debugfs", *opts, image.name], cwd=image.parent,
                            input=request.encode() if write else None,
                            capture_output=True, check=True, env=dict(os.environ, LC_ALL="C"))
    errors = [line for line in result.stderr.splitlines() if not line.startswith(b"debugfs ")]
    check(not errors, f"debugfs failed: {errors[:2]}")
    return result.stdout


def verify(image, entries):
    """Check image contents and metadata directly against the verified tar or additions."""
    for name, (mode, uid, gid, data) in entries.items():
        path = "/" + safe(name)
        info = debug(image, "stat " + path).decode()
        kind = {stat.S_IFDIR: "directory", stat.S_IFREG: "regular",
                stat.S_IFLNK: "symlink"}[stat.S_IFMT(mode)]
        check(re.search(rf"Type: {kind}\s+Mode:\s+0{stat.S_IMODE(mode):03o}\s", info)
              and re.search(rf"User:\s+{uid}\s+Group:\s+{gid}\s", info),
              f"Incorrect owner, type or mode at {path}")
        if kind == "directory":
            continue
        fast = re.search(r'^Fast link dest: "(.*)"$', info, flags=re.MULTILINE)
        actual = fast.group(1).encode() if fast else debug(image, "cat " + path)
        check(actual == data, f"Incorrect desktop contents at {path}")


def inject(image, additions):
    commands = []
    for index, (name, (mode, uid, gid, body)) in enumerate(sorted(additions.items())):
        path = "/" + safe(name)
        check(uid == gid == 0, "Unexpected owner")
        if stat.S_ISDIR(mode):
            commands.append(f"mkdir {path}")
        elif stat.S_ISLNK(mode):
            check(name == WANT and body == ("/" + UNIT).encode(), "Unexpected symlink")
            commands.append(f"symlink {path} /{UNIT}")
        else:
            check(stat.S_ISREG(mode) and name in RADIO | {COMMAND}, "Unexpected file")
            source = image.parent / f"body{index}"
            with source.open("xb") as target:
                target.write(body)
            commands.append(f"write {source.name} {path}")
        commands.extend(f"set_inode_field {path} {field} {value}" for field, value in
                        (("uid", 0), ("gid", 0), ("mode", f"0{mode:o}")))
    debug(image, "\n".join(commands) + "\n", write=True)


def tools_archive(tools, output, early, *, encrypted=False):
    check(set(early) == REGDB | RADIO and all(early.values()), "Invalid early firmware")
    arc["regular"](tools)
    init = read(tools.read_bytes(), {"init"})["init"]
    with output.open("xb") as raw, gzip.GzipFile(
            filename="", fileobj=raw, mode="wb", mtime=0, compresslevel=3) as dest:
        records = arc["scan"](tools, copy_to=dest)
        del records["init"]
        check(stat.S_ISLNK(int(records["lib"][0][14:22], 16))
              and records["lib"][1] == sha(b"usr/lib"), "Missing tools /lib symlink")
        put = arc["append"]
        put(dest, records, "init", 0o100755, init)
        if encrypted:
            put(dest, records, "sgl-luks-v18", 0o100444, b"luks-v18\n")
        else:
            put(dest, records, "sgl-full-v17", 0o100444, b"full-v17\n")
        for name, data in sorted(early.items()):
            parts = safe(name).split("/")
            for end in range(1, len(parts)):
                parent = "/".join(parts[:end])
                if parent not in records:
                    put(dest, records, parent, 0o40755, b"")
                check(stat.S_ISDIR(int(records[parent][0][14:22], 16)), "Unsafe firmware parent")
            put(dest, records, name, 0o100644, data)
        put(dest, records, "TRAILER!!!", 0, b"")
        dest.write(bytes(-dest.tell() % 512))
    check(arc["scan"](output) == records and all(records[k][1] == sha(v) for k, v in early.items()),
          "Early firmware readback mismatch")


def build(stage: Path, components: Path, tools: Path, *, encrypted=False) -> tuple[Path, Path, dict[str, bytes]]:
    check(stage.is_dir() and not stage.is_symlink(), "Expected private build stage")
    work = Path(os.environ["SGL_WORK_DIR"]).resolve(strict=True)
    tar = components / "wifi.tar.gz"
    original = deployment(work, tar, "sgl-yoga-luks-desktop-yoga-83qr" if encrypted else IMAGE)
    tree = wifi["desktop"](tar)
    added, entries, early = plan(tree, fw["fetch"](work / "wifi-firmware"))
    if encrypted:
        for name in ("usr/sbin/cryptsetup", "usr/sbin/dmsetup"):
            check(stat.S_ISREG(tree[name][0]) and tree[name][0] & 0o111, "Missing installed LUKS tools")
            entries[name] = tree[name]
    desktop, archive = stage / "system.ext4", stage / "tools.cpio.gz"
    with tempfile.TemporaryDirectory(dir=stage) as folder:
        image = Path(folder) / "system.ext4"
        with original.open("rb") as source, image.open("xb") as out:
            shutil.copyfileobj(source, out, 1024**2)
        check(digest(original) == digest(image), "Desktop copy mismatch")
        subprocess.run(["e2fsck", "-fn", image.resolve()], check=True)
        verify(image, {k: v for k, v in entries.items() if k not in added})
        inject(image, {k: entries[k] for k in added})
        subprocess.run(["e2fsck", "-fn", image.resolve()], check=True)
        verify(image, entries)
        tools_archive(tools, archive, early, encrypted=encrypted)
        os.link(image, desktop)
    return desktop, archive, early
