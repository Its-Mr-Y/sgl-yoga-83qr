"""Read the exact v1.3.1 SGL desktop ext4 payload for a diskless trial.

No paths on the build host are opened. The digest check precedes all parsing.
Only the extents, directories, regular files and links used by this payload
are supported. Never follow a symlink while walking the image.
"""
from collections import Counter
from hashlib import sha256
import stat
import struct


SIZE = 608174080
DIGEST = "591362e390963b7a2002e262f0b9611dcdad5c7f6eefce9f2f06e52a243be6ac"
BLOCK = 4096
EXTENTS = 0x80000


def require(ok, message):
    if not ok:
        raise ValueError(message)


def u16(data, off):
    return struct.unpack_from("<H", data, off)[0]


def u32(data, off):
    return struct.unpack_from("<I", data, off)[0]


def extents(root, block, depth=None):
    """Visit the extent tree in logical block order, including external leaves."""
    require(len(root) >= 12, "Short extent header")
    magic, count, capacity, level = struct.unpack_from("<4H", root)
    require(magic == 0xf30a and level <= 5 and (depth is None or depth == level)
            and count <= capacity <= (len(root) - 12) // 12, "Invalid extent header")
    for index in range(count):
        offset = 12 + index * 12
        if level:
            lo, hi = struct.unpack_from("<IH", root, offset + 4)
            yield from extents(block(lo | hi << 32), block, level - 1)
        else:
            logical, length, hi, lo = struct.unpack_from("<IHHI", root, offset)
            require(1 <= length <= 32768, "Unexpected unwritten or empty extent")
            yield logical, length, lo | hi << 32


def children(data):
    """Scan all directory blocks, skipping index placeholders and checksum tails."""
    require(len(data) and len(data) % BLOCK == 0, "Invalid directory size")
    offset = 0
    while offset < len(data):
        require(BLOCK - offset % BLOCK >= 8, "Truncated directory entry")
        number, length, size = struct.unpack_from("<IHB", data, offset)
        require(8 + size <= length <= BLOCK - offset % BLOCK and length % 4 == 0,
                "Invalid directory entry length")
        if number:
            name = data[offset+8:offset+8+size].decode("utf-8")
            require(name and "/" not in name and "\0" not in name, "Invalid filename")
            if name not in (".", ".."):
                yield name, number
        offset += length


class _Desktop:
    def __init__(self, data):
        require(isinstance(data, bytes) and len(data) == SIZE and sha256(data).hexdigest() == DIGEST,
                "Expected the pinned v1.3.1 desktop filesystem")
        self.data = data
        sb = data[1024:2048]
        flags = u32(sb, 96)
        self.count = u32(sb, 0)
        self.per_group = u32(sb, 40)
        self.inode_size = u16(sb, 88)
        self.stride = u16(sb, 254) if flags & 0x80 else 32
        require(u16(sb, 56) == 0xef53 and u32(sb, 24) == 2 and u32(sb, 20) == 0 and
                u32(sb, 4) * BLOCK == len(data) and flags & 0x42 == 0x42 and
                not flags & 0x14 and self.per_group and self.stride in (32, 64)
                and self.inode_size in (128, 256, 512), "Unsupported desktop filesystem layout")
        self.directories = set()
        self.links = Counter()
        self.expected = {}

    def block(self, number):
        require(0 < number < len(self.data) // BLOCK, "Bad metadata block")
        return self.data[number*BLOCK:(number+1)*BLOCK]

    def inode(self, number):
        require(1 <= number <= self.count, "Invalid inode number")
        group, index = divmod(number-1, self.per_group)
        gdt = BLOCK + self.stride * group
        table = u32(self.data, gdt+8)
        if self.stride == 64:
            table |= u32(self.data, gdt+40) << 32
        pos = table * BLOCK + index * self.inode_size
        require(table and pos + self.inode_size <= len(self.data), "Invalid inode table")
        return self.data[pos:pos+self.inode_size]

    def body(self, raw):
        size = u32(raw, 4) | u32(raw, 108) << 32
        flags = u32(raw, 32)
        require(size <= len(self.data), "Outsize file")
        if stat.S_ISLNK(u16(raw, 0)) and not flags & EXTENTS:
            require(0 < size <= 60, "Invalid short symlink")
            return raw[40:40+size]
        if size == 0:
            return b""
        require(flags & EXTENTS, "Unsupported inode storage")
        # Unallocated regions of sparse files read as zero.
        out = bytearray(size)
        end = 0
        for logical, length, physical in extents(raw[40:100], self.block):
            require(end <= logical and logical + length <= (size+BLOCK-1)//BLOCK
                    and 0 < physical and physical+length <= len(self.data)//BLOCK,
                    "Invalid data extent")
            end = logical + length
            left, right = logical * BLOCK, min(end * BLOCK, size)
            pos = physical * BLOCK
            out[left:right] = memoryview(self.data)[pos:pos+right-left]
        return bytes(out)

    def walk(self, path, number):
        raw = self.inode(number)
        mode, links = u16(raw, 0), u16(raw, 26)
        uid = u16(raw, 2) | u16(raw, 120) << 16
        gid = u16(raw, 24) | u16(raw, 122) << 16
        require(links and not u32(raw, 20), f"Inactive inode at /{path}")
        # The live archive carries POSIX modes and owners only.
        extra = 128 + u16(raw, 128) if len(raw) > 128 else 128
        require(not u32(raw, 104) and not u16(raw, 118) and
                (extra+4 > len(raw) or u32(raw, extra) != 0xea020000),
                f"Unsupported extended attributes at /{path}")
        if stat.S_ISDIR(mode):
            require(number not in self.directories, "Directory cycle or duplicate")
            self.directories.add(number)
            if path:
                yield path, mode, uid, gid, number, b""
            names = set()
            for name, child in sorted(children(self.body(raw))):
                require(name not in names, f"Duplicate directory entry {name}")
                names.add(name)
                if not path and name == "lost+found":
                    continue
                yield from self.walk(path + "/" + name if path else name, child)
        else:
            require(path and (stat.S_ISREG(mode) or stat.S_ISLNK(mode)),
                    f"Unsupported inode type at /{path}")
            self.links[number] += 1
            self.expected[number] = links
            yield path, mode, uid, gid, number, self.body(raw)


def members(data):
    """Yield (relative path, mode, uid, gid, inode number, body) parent first."""
    desktop = _Desktop(data)
    yield from desktop.walk("", 2)
    require(desktop.links == desktop.expected, "Incomplete desktop hard links")
