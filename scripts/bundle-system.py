"""Stage an ext4 payload inside SGL rescue RAM, with no mount or disk operation.

Only used after the external ext4 has passed the virtual installation rehearsal.
Preserve every existing non-trailer record, including device nodes and links.
"""
import gzip
import hashlib
from pathlib import Path
import stat
import runpy

v1 = runpy.run_path(str(Path(__file__).with_name("verify-iso")))
require = v1["require"]
LIMIT = 512 * 1024**2
FILES = ("payload", "payload/system.ext4", "payload/SHA256.TXT")


def walk(data):
    pos = 0
    while pos + 110 <= len(data):
        head = data[pos:pos+110]
        require(head[:6] in (b"070701", b"070702"), "expected newc archive")
        mode = int(head[14:22], 16)
        length = int(head[54:62], 16)
        namesize = int(head[94:102], 16)
        start = pos + 110
        end = start + namesize
        body = (end + 3) & ~3
        after = (body + length + 3) & ~3
        require(namesize > 1 and after <= len(data) and data[end-1] == 0, "truncated newc entry")
        name = data[start:end-1].decode("utf8").removeprefix("./")
        yield name, mode, pos, memoryview(data)[body:body+length]
        if name == "TRAILER!!!":
            require(length == 0 and not any(data[after:]), "unexpected trailing payload")
            return
        pos = after
    raise ValueError("missing newc trailer")


def record(output, ino, mode, name, data):
    label = name.encode("ascii") + b"\0"
    fields = (ino, mode, 0, 0, 2 if stat.S_ISDIR(mode) else 1, 0, len(data),
              0, 0, 0, 0, len(label), 0)
    output += b"070701" + "".join(f"{field:08x}" for field in fields).encode("ascii")
    output += label
    output += bytes(-len(output) % 4)
    output += data
    output += bytes(-len(output) % 4)


def verify(archive, expected):
    found = set()
    for name, mode, _, data in walk(archive):
        if name not in FILES:
            continue
        require(name not in found, "duplicate staged file")
        found.add(name)
        if name == FILES[0]:
            require(mode == stat.S_IFDIR | 0o500, "unexpected staging directory mode")
        else:
            require(mode == stat.S_IFREG | 0o400, "unexpected staging file mode")
            if name == FILES[1]:
                require(hashlib.sha256(data).hexdigest() == expected, "staged root mismatch")
            else:
                require(data == f"{expected}  system.ext4\n".encode(), "bad staged checksum")
    require(found == set(FILES), "incomplete staged payload")


def bundle(archive, root, digest):
    require(0 < len(root) <= LIMIT and root[1080:1082] == b"\x53\xef", "expected a small ext4 image")
    require(hashlib.sha256(root).hexdigest() == digest, "different root from VM test")
    trailer = None
    for name, _, pos, _ in walk(archive):
        require(name != "payload" and not name.startswith("payload/"), "reserved path exists")
        if name == "TRAILER!!!":
            trailer = pos
    require(trailer is not None, "missing trailer")
    data = bytearray(archive[:trailer])
    record(data, 0x30000001, stat.S_IFDIR | 0o500, FILES[0], b"")
    record(data, 0x30000002, stat.S_IFREG | 0o400, FILES[1], root)
    record(data, 0x30000003, stat.S_IFREG | 0o400, FILES[2], f"{digest}  system.ext4\n".encode())
    record(data, 0, 0, "TRAILER!!!", b"")
    data += bytes(-len(data) % 512)
    verify(data, digest)
    return data


def create(directory, rescue, root, digest):
    require(all(p.is_file() and not p.is_symlink() for p in (rescue, root)),
            "expected local preview files")
    require(root.stat().st_size <= LIMIT, "root exceeds 512 MiB RAM trial bound")
    target = directory / "combined.cpio.gz"
    data = bundle(gzip.decompress(rescue.read_bytes()), root.read_bytes(), digest)
    with target.open("xb") as dest:
        with gzip.GzipFile(filename="", fileobj=dest, mode="wb", mtime=0, compresslevel=5) as out:
            out.write(data)
    del data
    packed = target.read_bytes()
    v1["check_initrd"](packed)
    verify(gzip.decompress(packed), digest)
    return target
