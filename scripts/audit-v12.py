#!/usr/bin/env python3
"""Independently audit the Mahua DTB in the final image, including shared GENI addresses."""
from collections import defaultdict
from pathlib import Path
import runpy
import struct
import sys

media = runpy.run_path(str(Path(__file__).with_name("pack-v11.py")))
require = media["require"]


def nodes(data, locations=None):
    """Read the flattened tree's structure tokens without a system libfdt."""
    magic, size, pos, strings, _, _, _, _, slen, nlen = struct.unpack_from(">10I", data)
    end = pos + nlen
    require(magic == 0xd00dfeed and size == len(data) and end <= size and
            strings + slen <= size, "invalid DTB bounds")
    stack, props = [], {}
    while pos + 4 <= end:
        token, = struct.unpack_from(">I", data, pos)
        pos += 4
        if token == 1:
            stop = data.index(b"\0", pos, end)
            stack.append(data[pos:stop].decode("ascii"))
            name = "/".join(stack) or "/"
            require(name not in props, "duplicate node")
            props[name] = {}
            pos = (stop + 4) & ~3
        elif token == 2:
            require(stack, "unbalanced tree")
            stack.pop()
        elif token == 3:
            length, offset = struct.unpack_from(">II", data, pos)
            pos += 8
            require(stack and pos+length <= end and offset < slen, "invalid property")
            key = data[strings+offset:data.index(b"\0", strings+offset, strings+slen)].decode("ascii")
            path = "/".join(stack) or "/"
            require(key not in props[path], "duplicate DTB property")
            if locations is not None:
                locations[path, key] = pos
            props[path][key] = data[pos:pos+length]
            pos = (pos + length + 3) & ~3
        elif token == 9:
            require(not stack, "unterminated nodes")
            return props
        else:
            require(token == 4, "unknown DTB token")
    raise ValueError("missing end of tree")


def audit(props):
    require(props["/"]["compatible"] == b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0",
            "wrong board")
    gpios = props["/soc@0/pinctrl@f100000"]["gpio-reserved-ranges"]
    require(struct.unpack(">8I", gpios) == (4, 4, 10, 2, 44, 4, 65, 1), "GPIO reservations")
    cpus = {name: p for name, p in props.items()
            if name.startswith("/cpus/cpu@") and name.count("/") == 2}
    require(len(cpus) == 12, "CPU count")
    for cluster in range(2):
        for i in range(6):
            mpidr = (cluster << 16) | (i << 8)
            cpu = cpus[f"/cpus/cpu@{mpidr:x}"]
            ref = props[f"/cpus/cpu-map/cluster{cluster}/core{i}"]["cpu"]
            require(cpu["phandle"] == ref and int.from_bytes(cpu["reg"], "big") == mpidr,
                    "CPU map mismatch")
    groups = defaultdict(list)
    for path, node in props.items():
        parent, _, child = path.rpartition("/")
        if "@" in child and "reg" in node:
            groups[parent, child.split("@")[-1]].append(path)
    pairs = 0
    for group in groups.values():
        if len(group) < 2:
            continue
        enabled = [n for n in group if props[n].get("status", b"okay\0") in (b"okay\0", b"ok\0")]
        require(len(enabled) <= 1, f"multiple enabled siblings at shared address {enabled}")
        pairs += len(group) * (len(group) - 1) // 2
    print(f"Mahua CPU map and GPIO reservations verified. {pairs} shared-address pairs, no dual enable.")


def main(image):
    digest = media["verify"](image, mahua=True)
    disk = image.read_bytes()
    volume = media["v1"]["fat_reader"](disk, media["OFFSET"], int.from_bytes(disk[458:462], "little"))
    audit(nodes(volume("YOGA.DTB")))
    print(digest, image.name)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
