#!/usr/bin/env python3
"""Build a temporary Xfce session from the exact v1.3.1 Yoga installer image.

No block device, host mounts, chroot or host-side extraction of the root filesystem.
"""
import argparse
import gzip
import io
import json
import posixpath
from pathlib import Path
import re
import runpy
import stat
import struct
import sys
import zlib


HERE = Path(__file__).resolve().parent
base = runpy.run_path(str(HERE / "ssd-only.py"))
iso, media, audit = (base[key] for key in ("iso", "media", "audit"))
check, sha = base["check"], base["sha"]
RAW = "675147098a0c143b6245ced9e7587a6e3db511cdcc91c4ed78c698ae6cde7e83"
ROOTFS = "591362e390963b7a2002e262f0b9611dcdad5c7f6eefce9f2f06e52a243be6ac"
LABEL = "SGL-83QR-v1.4-Xfce-live"
CHANGES = (base["SSD"], base["PHY"])
REQUIRED = {"etc/fstab", "usr/lib/systemd/systemd", "usr/bin/startxfce4",
            "usr/bin/xfce4-session", "usr/sbin/useradd", "etc/lxdm/lxdm.conf",
            "etc/X11/xorg.conf.d/20-yoga.conf", "usr/lib/os-release",
            "usr/bin/bash", "usr/bin/passwd", "usr/lib/security/pam_unix.so",
            "usr/bin/Xorg", "usr/bin/xfce4-panel", "usr/bin/xfwm4", "usr/bin/xfce4-terminal",
            "usr/libexec/lxdm-greeter-gtk", "etc/lxdm/Xsession", "etc/pam.d/lxdm",
            "etc/systemd/system/display-manager.service", "etc/systemd/system/default.target",
            "etc/systemd/system/getty.target.wants/getty@tty2.service",
            "etc/systemd/system/ctrl-alt-del.target"}
TTY1 = "etc/systemd/system/getty.target.wants/getty@tty1.service"
SHUTDOWN = "etc/systemd/system/ctrl-alt-del.target"
POWER_OFF = b"/usr/lib/systemd/system/poweroff.target"


def live_tree(data):
    check(sha(data) == base["MODIFIED"], "Wrong v1.3.1 DTB")
    positions = {}
    expected = audit["nodes"](data, positions)
    tree = bytearray(data)
    for name in sorted(CHANGES, key=lambda p: positions[p, "status"], reverse=True):
        start = positions[name, "status"]
        check(tree[start:start+8] == b"okay\0\0\0\0", "Unexpected PCIe5 status")
        struct.pack_into(">I", tree, start-8, 9)
        tree[start:start+8] = b"disabled\0\0\0\0"
        expected[name]["status"] = b"disabled\0"
    for field in (4, 12, 36):
        struct.pack_into(">I", tree, field, struct.unpack_from(">I", data, field)[0]+8)
    tree = bytes(tree)
    nodes = audit["nodes"](tree)
    audit["audit"](nodes)
    check(nodes == expected, "Unexpected board change")
    hosts = [node for node in nodes.values() if "linux,pci-domain" in node]
    check(len(hosts) == 4 and all(n.get("status") == b"disabled\0" for n in hosts),
          "Live guest must have no PCIe host")
    return tree


def tools_and_root(archive, dest):
    # Input digest is pinned by build(). Preserve the toolset in its original
    # order, including any hard links. Drop the entire installation payload.
    root = None
    kept = {}
    with gzip.open(io.BytesIO(archive), "rb") as stream:
        while True:
            header = stream.read(110)
            check(len(header) == 110 and header[:6] in (b"070701", b"070702"), "Expected newc")
            size, length = (int(header[p:p+8], 16) for p in (54, 94))
            check(1 < length < 4096, "Invalid filename length")
            label = stream.read(length)
            name = label[:-1].decode("ascii").removeprefix("./")
            check(label[-1:] == b"\0" and not name.startswith("/") and ".." not in name.split("/"),
                  "Unsafe path")
            prefix = header + label + stream.read(-(110+length) % 4)
            body = stream.read(size)
            pad = stream.read(-size % 4)
            check(len(body) == size, "Truncated input")
            if name == "TRAILER!!!":
                check(not size and not any(stream.read()), "Invalid trailer")
                break
            if name == "payload/system.ext4":
                check(root is None and sha(body) == ROOTFS, "Desktop checksum mismatch")
                root = body
            if name in ("init", "install-mode", "fs-block-size", "payload") or name.startswith("payload/"):
                continue
            dest.write(prefix)
            dest.write(body)
            dest.write(pad)
            kept[name or "."] = sha(body)
    check(root is not None, "Missing desktop")
    return root, kept


def live_fstab(data):
    lines = data.splitlines(keepends=True)
    rows = [s for s in lines if s.split()[:2] == [b"/dev/root", b"/"]]
    check(len(rows) == 1, "Missing original root entry")
    return b"".join(s for s in lines if s != rows[0])


def session_file(path, mode, body):
    """Limit root changes to volatile startup, console choice and a shutdown fallback."""
    if path == "etc/fstab":
        check(stat.S_ISREG(mode), "Invalid fstab")
        return live_fstab(body)
    if path == TTY1:
        # The final packaged filesystem re-enabled tty1 after the recipe ran.
        check(stat.S_ISLNK(mode) and body == b"/usr/lib/systemd/system/getty@.service",
              "Unexpected tty1 configuration")
        return None
    if path == SHUTDOWN:
        check(stat.S_ISLNK(mode) and body == b"/usr/lib/systemd/system/reboot.target",
              "Unexpected reboot shortcut")
        return POWER_OFF
    return body


def archive(original):
    members = runpy.run_path(str(HERE / "live-ext4.py"))["members"]
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, filename="", mode="wb", mtime=0, compresslevel=3) as dest:
        root, expected = tools_and_root(original, dest)

        def put(name, mode, uid, gid, body):
            check(name not in expected and name, "Duplicate archive entry")
            filename = name.encode("utf-8") + b"\0"
            fields = (0x50000000 + len(expected), mode, uid, gid, 2 if stat.S_ISDIR(mode) else 1,
                      0, len(body), 0, 0, 0, 0, len(filename), 0)
            head = b"070701" + b"".join(b"%08x" % n for n in fields) + filename
            dest.write(head + bytes(-len(head) % 4))
            dest.write(body)
            dest.write(bytes(-len(body) % 4))
            if name != "TRAILER!!!":
                expected[name] = sha(body)

        put("init", 0o100755, 0, 0, (HERE / "live-init").read_bytes())
        put("live-root", 0o040755, 0, 0, b"")
        verify, links = {}, {}
        directories = {""}
        for path, mode, uid, gid, ino, body in members(root):
            check(path and all(p not in ("", ".", "..") for p in path.split("/"))
                  and path.rpartition("/")[0] in directories, "Unsafe or unordered filesystem")
            check(stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode),
                  "Unsupported desktop file")
            if stat.S_ISDIR(mode):
                directories.add(path)
            body = session_file(path, mode, body)
            if body is None:
                continue
            if stat.S_ISLNK(mode):
                links[path] = body.decode("utf-8")
            # Each name is self-contained, including aliases of the same inode.
            put("live-root/" + path, mode, uid, gid, body)
        check(links.get(SHUTDOWN) == POWER_OFF.decode() and "live-root/" + TTY1 not in expected,
              "Unexpected live console configuration")
        for key in sorted(REQUIRED):
            path = key
            for _ in range(16):
                if path not in links:
                    break
                path = posixpath.normpath(posixpath.join("/", posixpath.dirname(path), links[path])).lstrip("/")
            check("live-root/" + path in expected and path not in directories and path not in links,
                  f"Missing desktop file {key}")
            verify[path] = expected["live-root/" + path]
        put("live-checksums", 0o100444, 0, 0,
            "".join(f"{digest}  {path}\n" for path, digest in sorted(verify.items())).encode())
        put("TRAILER!!!", 0, 0, 0, b"")
        dest.write(bytes(-dest.tell() % 512))
    data = buffer.getvalue()
    records = base["entries"](data)
    check({k: v[1] for k, v in records.items()} == expected, "Live archive differs from input")
    check(not any(k in ("install-mode", "payload", "fs-block-size") or k.startswith("payload/")
                  for k in records), "Installer material present")
    return data, len(records)


def build(source, output, revision):
    check(re.fullmatch("[a-f0-9]{40}", revision), "Expected a source commit")
    check(source.is_file() and not source.is_symlink() and source.stat().st_size == 131072000,
          "Expected an archived v1.3.1 raw IMG file")
    raw = source.read_bytes()
    check(sha(raw) == RAW, "Wrong base image")
    boot = base["files"](raw)
    dtb = live_tree(boot["YOGA.DTB"])
    ram, count = archive(boot["INITRD.GZ"])
    print(f"Live archive verified with {count} entries, {len(ram)} compressed bytes", flush=True)
    fat = runpy.run_path(str(HERE / "live-fat.py"))
    live = fat["rebuild"](raw, dtb, ram)
    after = base["files"](live)
    for path in media["NAMES"]:
        check(after[path] == {"INITRD.GZ": ram, "YOGA.DTB": dtb}.get(path, boot[path]),
              "Unexpected change in " + path)
    disk = iso["build"](live, "live")
    check(iso["verify"](disk, live, "live") == sha(disk), "Live ISO audit failed")
    output.mkdir(exist_ok=False)
    img, optical = (output / (LABEL + ext) for ext in (".img", ".iso"))
    digests = {img.name: base["save"](img, live)}
    check(media["verify"](img, mahua=True) == digests[img.name], "Live IMG audit failed")
    digests[optical.name] = base["save"](optical, disk)
    digests.update({name: sha(data) for name, data in after.items()})
    report = dict(commit=revision, variant="live", base_img_sha256=RAW, rootfs_sha256=ROOTFS,
                  tests={"disabled-pcie": "pass", "live-archive": "pass", "media-readback": "pass"},
                  entries=count, sha256=digests, hardware="untested", emulation="untested")
    with (output / "live-results.json").open("xb") as stream:
        stream.write((json.dumps(report, indent=2)+"\n").encode())
    print(digests[optical.name], optical)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    try:
        build(args.source, args.output, args.revision)
    except (ValueError, KeyError, OSError, EOFError, struct.error, zlib.error) as exc:
        sys.exit(f"Live desktop build stopped: {exc}")
