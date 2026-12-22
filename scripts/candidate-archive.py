"""Stream the pinned Yoga newc archives in memory, without extracting files."""

import gzip
import hashlib
import io
from pathlib import Path, PurePosixPath
import re
import runpy
import stat


arc = runpy.run_path(str(Path(__file__).with_name("installer-archive.py")))
exact, require = arc["exact"], arc["require"]
LIMIT = 1024**3  # The outer archive contains a 580 MiB ext4 image.


def _header(src):
    head = exact(src, 110)
    require(re.fullmatch(rb"070701[0-9a-fA-F]{104}", head), "expected unchecksummed newc")
    fields = [int(head[i:i+8], 16) for i in range(6, 110, 8)]
    mode, links, size, length, checksum = fields[1], fields[4], fields[6], fields[11], fields[12]
    require(1 < length <= 4096 and checksum == 0, "invalid newc header")
    label = exact(src, length)
    pad = exact(src, -(110 + length) % 4)
    require(label[-1:] == b"\0" and b"\0" not in label[:-1] and not any(pad),
            "invalid newc name or padding")
    name = label[:-1].decode("utf-8")
    if name == "TRAILER!!!":
        require(size == mode == 0, "invalid newc trailer")
    else:
        name = name.removeprefix("./")
        key = PurePosixPath(name)
        require(name == str(key) and not key.is_absolute() and ".." not in key.parts
                and name != "TRAILER!!!", "unsafe newc name")
        require(links and stat.S_IFMT(mode) in (stat.S_IFDIR, stat.S_IFREG, stat.S_IFLNK,
                                               stat.S_IFCHR, stat.S_IFBLK, stat.S_IFIFO, stat.S_IFSOCK)
                and (name != "." or stat.S_ISDIR(mode))
                and (not size or stat.S_ISREG(mode) or stat.S_ISLNK(mode)), "invalid newc mode")
    require(src.tell() + size <= LIMIT, "oversized input archive")
    return name, head + label + pad, mode, links, size


def _process(src, names, out=None, replacements=None, boot_disk=None):
    expected, selected = {}, {}
    while True:
        name, prefix, mode, links, size = _header(src)
        if name == "TRAILER!!!":
            break
        require(name not in expected, f"duplicate member: {name}")
        if name == "init" or (out is not None and name in names):
            require(stat.S_ISREG(mode) and links == 1 and size, f"invalid regular file: {name}")
        if out is None and name in names:
            selected[name] = exact(src, size)
            digest = None
        elif out is not None and name in names:
            arc["transfer"](src, size)
            data = replacements[name]
            prefix = prefix[:54] + b"%08x" % len(data) + prefix[62:]
            out.write(prefix)
            out.write(data)
            digest = hashlib.sha256(data).hexdigest()
        else:
            if out is not None:
                out.write(prefix)
            digest = arc["transfer"](src, size, out)
        pad = exact(src, -size % 4)
        require(not any(pad), "unexpected member padding")
        if out is not None:
            if name in names:
                pad = bytes(-len(data) % 4)
            out.write(pad)
            require(out.tell() <= LIMIT, "oversized output archive")
        expected[name] = (prefix, digest, pad)
    require("init" in expected and names <= expected.keys(), "missing archive member")
    for name in expected:
        for parent in PurePosixPath(name).parents:
            if str(parent) in expected:
                require(stat.S_ISDIR(int(expected[str(parent)][0][14:22], 16)),
                        "member below a non-directory")
    tail = src.read(512)
    require(len(tail) < 512 and not any(tail), "unexpected data after trailer")
    if out is None:
        return selected
    if boot_disk is not None:
        require(not any(key.startswith("boot-disk/") for key in expected), "boot-disk conflict")
        arc["append"](out, expected, "boot-disk", 0o100755, boot_disk)
    out.write(prefix)
    out.write(bytes(-out.tell() % 512))
    require(out.tell() <= LIMIT, "oversized output archive")
    return expected


def read(initrd: bytes, names: set[str]) -> dict[str, bytes]:
    """Read selected canonical names, validating the complete input including the trailer."""
    with gzip.GzipFile(fileobj=io.BytesIO(initrd), mode="rb") as src:
        return _process(src, set(names))


def repack(initrd: bytes, replacements: dict[str, bytes], *, boot_disk=None) -> bytes:
    """Replace existing single-link files, optionally adding the installed-system launcher."""
    for body in [*replacements.values(), *([] if boot_disk is None else [boot_disk])]:
        require(isinstance(body, bytes) and 0 < len(body) <= LIMIT, "invalid replacement bytes")
    result = io.BytesIO()
    with gzip.GzipFile(fileobj=io.BytesIO(initrd), mode="rb") as src, gzip.GzipFile(
            fileobj=result, filename="", mode="wb", mtime=0, compresslevel=3) as out:
        expected = _process(src, set(replacements), out, replacements, boot_disk)
    data = result.getvalue()
    actual = arc["scan"](io.BytesIO(data))
    require(list(actual) == list(expected) and actual == expected, "newc member readback mismatch")
    return data
