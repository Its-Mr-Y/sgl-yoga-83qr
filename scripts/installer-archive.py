"""Repackage the Yocto tools initramfs without extracting it or mounting ext4."""

import gzip
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import stat
import tempfile


SCRIPTS = Path(__file__).resolve().parent
CHUNK = 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def regular(path):
    require(not path.is_symlink() and path.is_file(), f"expected regular file: {path}")
    size = path.stat().st_size
    require(0 < size <= 0xffffffff, f"invalid newc file size: {path}")
    return size


def exact(stream, size):
    data = stream.read(size)
    require(len(data) == size, "truncated newc archive")
    return data


def transfer(stream, size, out=None):
    digest = hashlib.sha256()
    while size:
        block = exact(stream, min(size, CHUNK))
        digest.update(block)
        if out is not None:
            out.write(block)
        size -= len(block)
    return digest.hexdigest()


def scan(path, copy_to=None):
    """Keep each original header, filename, padding and body hash for comparison."""
    records = {}
    with gzip.open(path, "rb") as src:
        while True:
            head = exact(src, 110)
            require(head[:6] in (b"070701", b"070702"), "expected newc archive")
            fields = [int(head[i:i+8], 16) for i in range(6, 110, 8)]
            mode, links, size, namesize = fields[1], fields[4], fields[6], fields[11]
            require(1 < namesize <= 4096 and size >= 0, "invalid newc lengths")
            label = exact(src, namesize)
            raw = label.rstrip(b"\0")
            require(raw and raw != label and b"\0" not in raw, "invalid cpio filename")
            key = PurePosixPath(os.fsdecode(raw))
            require(".." not in key.parts, "unsafe cpio filename")
            name = str(PurePosixPath("/", key)).lstrip("/") or "."
            require(name not in records, f"duplicate cpio entry: {name}")
            prefix = head + label + exact(src, -(110 + namesize) % 4)
            if raw == b"TRAILER!!!":
                require(size == 0, "unexpected trailer content")
                while block := src.read(CHUNK):
                    require(not any(block), "unexpected data after trailer")
                break
            require(name != "TRAILER!!!", "invalid trailer path")
            if copy_to is not None:
                require(key.name != "" or stat.S_ISDIR(mode), "invalid archive root")
                require(name.split("/")[0] not in ("payload", "install-mode", "fs-block-size")
                        and not name.startswith("init/"), f"reserved cpio entry: {name}")
            if name == "init":
                require(stat.S_ISREG(mode) and links == 1 and size, "invalid /init")
            out = copy_to if name != "init" else None
            if out is not None:
                out.write(prefix)
            digest = transfer(src, size, out)
            pad = exact(src, -size % 4)
            if out is not None:
                out.write(pad)
            records[name] = (prefix, digest, pad)
    require("init" in records, "missing /init")
    return records


def append(out, records, name, mode, source, *, uid=0, gid=0):
    require(name not in records, f"duplicate cpio entry: {name}")
    require(0 <= uid <= 0xffffffff and 0 <= gid <= 0xffffffff, "invalid cpio owner")
    literal = isinstance(source, bytes)
    size = len(source) if literal else regular(source)
    label = name.encode("utf-8") + b"\0"
    require(1 < len(label) <= 4096 and b"\0" not in label[:-1], "invalid cpio name")
    fields = (0x40000000 + len(records), mode, uid, gid, 2 if stat.S_ISDIR(mode) else 1,
              0, size, 0, 0, 0, 0, len(label), 0)
    prefix = b"070701" + b"".join(b"%08x" % n for n in fields) + label
    prefix += bytes(-len(prefix) % 4)
    out.write(prefix)
    with (io.BytesIO(source) if literal else source.open("rb")) as src:
        digest = transfer(src, size, out)
        require(not src.read(1), f"file grew while reading: {name}")
    pad = bytes(-size % 4)
    out.write(pad)
    if name != "TRAILER!!!":
        records[name] = (prefix, digest, pad)
    return digest


def build(target, tools, init, payload=None, vm=False):
    require(not os.path.lexists(target), f"output already exists: {target}")
    regular(tools)
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        temp = Path(directory) / target.name
        with temp.open("xb") as dest, gzip.GzipFile(
                filename="", fileobj=dest, mode="wb", mtime=0, compresslevel=3) as out:
            records = scan(tools, out)
            del records["init"]
            append(out, records, "init", stat.S_IFREG | 0o755, SCRIPTS / init)
            if payload is not None:
                append(out, records, "install-mode", 0o100400, b"vm\n" if vm else b"yoga\n")
                with payload["system.ext4"].open("rb") as rootfs:
                    rootfs.seek(1048)
                    shift = int.from_bytes(exact(rootfs, 4), "little")
                require(shift in (0, 1, 2), "Unsupported ext4 block size")
                append(out, records, "fs-block-size", 0o100400, f"{1024 << shift}\n".encode())
                append(out, records, "payload", 0o040500, b"")
                manifest = ""
                for name, path in payload.items():
                    digest = append(out, records, "payload/" + name, 0o100400, path)
                    manifest += f"{digest}  {name}\n"
                append(out, records, "payload/SHA256.TXT", 0o100400, manifest.encode())
            append(out, records, "TRAILER!!!", 0, b"")
            out.write(bytes(-out.tell() % 512))
        require(scan(temp) == records, "initramfs round-trip verification failed")
        # Atomic, exclusive publication on the same filesystem as the build stage.
        if os.name == "nt":
            temp.rename(target)  # Windows rename refuses an existing destination.
        else:
            os.link(temp, target)
    return target


def make_installed(stage, tools):
    return build(stage / "installed.cpio.gz", tools, "disk-init")


def make_installer(stage, tools, desktop, kernel, loader, dtb, installed, vm=False):
    require(type(vm) is bool, "expected boolean vm flag")
    regular(desktop)
    with desktop.open("rb") as f:
        f.seek(1080)
        require(f.read(2) == b"\x53\xef", "missing ext4 superblock magic")
    payload = {"BOOTAA64.EFI": loader, "SGL.EFI": kernel, "YOGA.DTB": dtb,
               "INITRD.GZ": installed, "system.ext4": desktop}
    target = stage / ("vm-installer.cpio.gz" if vm else "installer.cpio.gz")
    return build(target, tools, "installer-init", payload, vm)
