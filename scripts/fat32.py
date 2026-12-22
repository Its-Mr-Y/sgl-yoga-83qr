"""Write the installer's MBR + FAT32 boot image in pure Python, so mtools is not needed.

Matches the layout pack-v11.py gets from mformat: one ESP at LBA 2048, 512-byte clusters,
two FATs. Files are contiguous. The result goes through the same pack-v11 audit.
"""
from hashlib import sha256
import os
from pathlib import Path
import runpy
import struct

pack = runpy.run_path(str(Path(__file__).with_name("pack-v11.py")))
require, NAMES, START, OFFSET = (pack[k] for k in ("require", "NAMES", "START", "OFFSET"))
END, RESERVED = 0x0fffffff, 32
DATE = (2026 - 1980) << 9 | 12 << 5 | 22


def entry(name, attr, cluster, size):
    stem, _, ext = name.partition(".")
    label = name.encode().ljust(11) if attr == 8 or name in (".", "..") else \
        stem.encode().ljust(8) + ext.encode().ljust(3)
    require(len(label) == 11 and name == name.upper(), "Expected an 8.3 name")
    return struct.pack("<11sBBBHHHHHHHI", label, attr, 0, 0, 0, DATE, DATE, cluster >> 16,
                       0, DATE, cluster & 0xffff, size)


def build(blobs, output):
    """blobs: the four boot files in NAMES order. Returns the image SHA-256."""
    files = dict(zip(NAMES, blobs))
    files["SHA256.TXT"] = "".join(f"{sha256(b).hexdigest()}  {n}\n" for n, b in files.items()).encode()
    used = sum(len(b) for b in blobs)
    sectors = max(64, (used + used // 16 + OFFSET - 1) // OFFSET + 4) * START
    fatlen = 1
    while (sectors - RESERVED - 2 * fatlen + 2) * 4 > fatlen * 512:
        fatlen += 1
    clusters = sectors - RESERVED - 2 * fatlen
    require(clusters >= 65525, "Too small for FAT32")
    fat = [0x0ffffff8, END, END, END, END]      # Media, reserved, root (2), EFI (3), BOOT (4).
    where = {}
    for name, body in files.items():
        count = (len(body) + 511) // 512
        where[name] = first = len(fat)
        fat.extend(range(first + 1, first + count))
        fat.append(END)
    require(len(fat) <= clusters + 2, "Files do not fit")
    table = struct.pack(f"<{len(fat)}I", *fat)

    disk = bytearray(OFFSET + sectors * 512)
    disk[440:444] = os.urandom(4)
    struct.pack_into("<B3sB3sII", disk, 446, 0, b"\x20\x21\x00", 0xef, b"\xfe\xff\xff", START, sectors)
    disk[510:512] = b"\x55\xaa"
    boot = bytearray(512)
    boot[:11] = b"\xeb\x58\x90MTOO4043"
    struct.pack_into("<HBHBHHBHHHII", boot, 11, 512, 1, RESERVED, 2, 0, 0, 0xf8, 0, 63, 255, START, sectors)
    struct.pack_into("<IHHIHH", boot, 36, fatlen, 0, 0, 2, 1, 6)
    struct.pack_into("<BBB4s11s8s", boot, 64, 0x80, 0, 0x29, os.urandom(4), b"SGL83QR    ", b"FAT32   ")
    boot[510:512] = b"\x55\xaa"
    info = bytearray(512)
    info[:4], info[484:488], info[508:512] = b"RRaA", b"rrAa", b"\0\0\x55\xaa"
    struct.pack_into("<II", info, 488, clusters + 2 - len(fat), len(fat))
    for sector, body in ((0, boot), (1, info), (6, boot), (7, info)):
        disk[OFFSET + sector*512:OFFSET + sector*512 + 512] = body
    for copy in range(2):
        at = OFFSET + (RESERVED + copy * fatlen) * 512
        disk[at:at + len(table)] = table

    def put(cluster, body):
        at = OFFSET + (RESERVED + 2 * fatlen + cluster - 2) * 512
        disk[at:at + len(body)] = body
    put(2, entry("SGL83QR", 8, 0, 0) + entry("EFI", 16, 3, 0) +
        b"".join(entry(n, 32, where[n], len(files[n])) for n in (*NAMES[1:], "SHA256.TXT")))
    put(3, entry(".", 16, 3, 0) + entry("..", 16, 0, 0) + entry("BOOT", 16, 4, 0))
    put(4, entry(".", 16, 4, 0) + entry("..", 16, 3, 0) +
        entry("BOOTAA64.EFI", 32, where[NAMES[0]], len(blobs[0])))
    for name, body in files.items():
        put(where[name], body)
    with Path(output).open("xb") as stream:
        stream.write(disk)
    return pack["verify"](Path(output), mahua=True)
