#!/usr/bin/env python3
"""Derive INITRD.GZ and YOGA.DTB for the hardware kernel from the verified v1.8 boot files.

hw-boot.py V18_DIR QCA_DIR OUT_DIR   Nothing is installed.
V18_DIR holds YOGA.DTB and INITRD.GZ. QCA_DIR holds the WCN7850 Bluetooth files from
linux-firmware at the revision in docs/results/v18-build.json. Firmware stays out of Git.
"""
import gzip
from hashlib import sha256
import json
from pathlib import Path
import runpy
import struct
import sys

HERE = Path(__file__).resolve().parent
RECORD = json.loads((HERE.parent / "docs/results/v18-build.json").read_text())["sha256"]
PMIC = "/soc@0/arbiter@c400000/spmi@c448000/pmic@b"
QCA = {
    "hmtbtfw20.tlv": "f1c00f4640a5c4e5dc36a2574d3d1d0afcfd1ab58a84f217dce4b1bb73cba981",
    "hmtnv20.b10f": "f8d027c5f0ea54456d23b903c55e1a87b06df97ff26b83e3fd02ac6b265b5264",
    "hmtnv20.b112": "f8d027c5f0ea54456d23b903c55e1a87b06df97ff26b83e3fd02ac6b265b5264",
    "hmtnv20.b201": "eefc6129b92ed191ada72357520d5e6c329508d95c12cc7edde9c52f5a04eec5",
    "hmtnv20.b202": "fac87e4e413ef28f4f8a74360429ba8c0c689a993bc0e75af61a55fc32d8f3e7",
    "hmtnv20.bin": "c26b340bbc8b617304610c774627ac4879194705eea7a7c7b13e3593903befd9",
}
NOTICES = ("LICENSE.qcom", "NOTICE.qca")


def check(ok, why):
    if not ok:
        raise ValueError(why)


def pinned(path, digest):
    data = path.read_bytes()
    check(sha256(data).hexdigest() == digest, f"Unexpected {path.name}")
    return data


def board(original):
    """Enable the SMB2370 whose USB repeater the third Type-C port needs."""
    audit = runpy.run_path(str(HERE / "audit-v12.py"))
    offsets = {}
    expected = audit["nodes"](original, offsets)
    check(expected[PMIC]["status"] == b"disabled\0" and
          expected[PMIC + "/phy@fd00"]["status"] == b"okay\0", "Unexpected SMB2370 state")
    pos = offsets[PMIC, "status"]
    tree = bytearray(original)
    # Shrink the twelve padded bytes of "disabled" to eight for "okay".
    tree[pos:pos + 12] = b"okay\0\0\0\0"
    struct.pack_into(">I", tree, pos - 8, 5)
    for field in (4, 12, 36):
        size, = struct.unpack_from(">I", original, field)
        struct.pack_into(">I", tree, field, size - 4)
    expected[PMIC]["status"] = b"okay\0"
    result = bytes(tree)
    nodes = audit["nodes"](result)
    check(nodes == expected, "More than one property changed")
    audit["audit"](nodes)
    return result


def cpio(files):
    """A reproducible newc archive. Later archives replace earlier files at boot."""
    out = bytearray()
    entries = [*files, ("TRAILER!!!", 0, b"")]
    for ino, (name, mode, data) in enumerate(entries, 1):
        raw = name.encode() + b"\0"
        fields = (ino, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(raw), 0)
        out += b"070701" + b"".join(b"%08X" % f for f in fields) + raw
        out += bytes(-len(out) % 4) + data
        out += bytes(-len(out) % 4)
    return bytes(out)


def append(initrd, files):
    return initrd + bytes(-len(initrd) % 4) + gzip.compress(cpio(files), mtime=0)


def main(v18, qca, out):
    base = "usr/lib/firmware/qca"
    files = [("init", 0o100755, (HERE / "luks-disk-init").read_bytes()), (base, 0o040755, b"")]
    files += [(f"{base}/{n}", 0o100644, pinned(qca / n, h)) for n, h in QCA.items()]
    files += [(f"{base}/{n}", 0o100644, (qca / n).read_bytes()) for n in NOTICES]
    initrd = append(pinned(v18 / "INITRD.GZ", RECORD["installed.cpio.gz"]), files)
    dtb = board(pinned(v18 / "YOGA.DTB", RECORD["YOGA.DTB"]))
    out.mkdir(parents=True, exist_ok=True)
    for name, data in (("INITRD.GZ", initrd), ("YOGA.DTB", dtb)):
        (out / name).write_bytes(data)
        print(sha256(data).hexdigest(), name)


if __name__ == "__main__":
    check(len(sys.argv) == 4, __doc__)
    main(*map(Path, sys.argv[1:]))
