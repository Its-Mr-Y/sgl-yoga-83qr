#!/usr/bin/env python3
"""Derive a PCIe5-only Yoga installer from the exact archived v1.3 raw image.

No drive handles, mounts or Linux build host needed. Only the radio controllers
and their PHYs change in both copies of the DTB. Verify every archive member
and keep the original FAT allocation or stop.
"""
import argparse
import gzip
import io
import json
from pathlib import Path
import re
import runpy
import struct
import sys
import zlib


HERE = Path(__file__).resolve().parent
iso = runpy.run_path(str(HERE / "make-v12-iso.py"))
audit, media, check = iso["audit"], iso["media"], iso["check"]
arc = runpy.run_path(str(HERE / "installer-archive.py"))
BASE = "d5beab20d75d29aa6232553a7fe562058872eee36289e32c051b024312668680"
ORIGINAL = "c6f44bf653b746db4d54de632d2ad1b7596e54edc3f5f45593ba78112ad56abf"
MODIFIED = "77c083513aad423667db36fc887d2ef42eb96f60502a3372e3d8704ad3b7bf37"
LABEL = "SGL-83QR-v1.3.1-Xfce-installer"
RADIOS = ("/soc@0/pcie@1bf0000", "/soc@0/phy@1bf6000",
          "/soc@0/pcie@1c00000", "/soc@0/phy@1c06000")
SSD = "/soc@0/pcie@1b40000"
PHY = "/soc@0/phy@1b50000"
DT = "payload/YOGA.DTB"
MANIFEST = "payload/SHA256.TXT"
sha = iso["sha"]


def check_tree(old, new):
    """No changes to clocks, power rails, GPIOs, PCIe5, IOMMU or the display."""
    audit["audit"](new)
    expected = {path: props.copy() for path, props in old.items()}
    for path in RADIOS:
        check(old[path]["status"] == b"okay\0", "Unexpected radio status")
        expected[path]["status"] = b"disabled\0"
    check(new == expected, "Unexpected DTB difference")
    active = {name for name, props in new.items()
              if "linux,pci-domain" in props and props.get("status", b"okay\0") in (b"okay\0", b"ok\0")}
    host, port = new[SSD], new[SSD + "/pcie@0"]
    check(active == {SSD} and host["linux,pci-domain"] == struct.pack(">I", 5)
          and host["vddpe-3v3-supply"] == new["/regulator-nvme"]["phandle"]
          and host["iommu-map"][4:8] == new["/soc@0/iommu@15480000"]["phandle"]
          and port["phys"] == new[PHY]["phandle"] and new[PHY]["status"] == b"okay\0",
          "Incorrect SSD configuration")


def ssd_tree(data):
    check(sha(data) == ORIGINAL, "Requires the verified v1.2/v1.3 Mahua DTB")
    offsets = {}
    old = audit["nodes"](data, offsets)
    tree = bytearray(data)
    # FDT_PROP length precedes the name offset. The padded string grows 8 -> 12.
    for start in sorted((offsets[p, "status"] for p in RADIOS), reverse=True):
        check(tree[start:start+8] == b"okay\0\0\0\0", "Unexpected DTB property layout")
        struct.pack_into(">I", tree, start-8, 9)
        tree[start:start+8] = b"disabled\0\0\0\0"
    for off in (4, 12, 36):  # totalsize, off_dt_strings, size_dt_struct
        struct.pack_into(">I", tree, off, struct.unpack_from(">I", data, off)[0] + len(tree)-len(data))
    result = bytes(tree)
    check_tree(old, audit["nodes"](result))
    check(sha(result) == MODIFIED, "Unexpected PCIe5-only board image")
    return result


def entries(data):
    return arc["scan"](io.BytesIO(data))


def repack(data, dtb):
    """Preserve each unrelated newc entry verbatim, including the installation gates."""
    before = entries(data)
    check(before[DT][1] == ORIGINAL and sha(dtb) == MODIFIED, "Mismatched installed DTB")
    check(before["install-mode"][1] == sha(b"yoga\n"), "Expected a manual hardware installer")
    expected = before.copy()
    buffer = io.BytesIO()
    with gzip.open(io.BytesIO(data), "rb") as source, gzip.GzipFile(
            fileobj=buffer, filename="", mode="wb", mtime=0, compresslevel=3) as dest:
        for key, (header, digest, pad) in before.items():
            check(arc["exact"](source, len(header)) == header, "Unexpected archive header")
            size = int(header[54:62], 16)
            if key in (DT, MANIFEST):
                check(header[:6] == b"070701", "Expected newc without CRC")
                original = arc["exact"](source, size)
                if key == DT:
                    body = dtb
                else:
                    line = ORIGINAL.encode() + b"  YOGA.DTB\n"
                    check(original.count(line) == 1, "Unexpected DTB checksum record")
                    body = original.replace(line, MODIFIED.encode() + b"  YOGA.DTB\n")
                header = header[:54] + b"%08x" % len(body) + header[62:]
                check(-len(body) % 4 == len(pad), "Changed entry alignment")
                expected[key] = (header, sha(body), pad)
                dest.write(header)
                dest.write(body)
            else:
                dest.write(header)
                check(arc["transfer"](source, size, dest) == digest, "Input member changed")
            check(arc["exact"](source, len(pad)) == pad, "Unexpected newc padding")
            dest.write(pad)
        # scan() has checked the trailer. Restore 512-byte alignment after the growth.
        tail = source.read()
        check(tail[110:121] == b"TRAILER!!!\0" and not any(tail[121:]), "Invalid newc trailer")
        dest.write(tail[:124])
        dest.write(bytes(-dest.tell() % 512))
    result = buffer.getvalue()
    check(entries(result) == expected, "Installer member readback mismatch")
    return result


def replace_files(raw, replacements):
    """Edit only existing contiguous extents in an in-memory copy of the pinned IMG."""
    check(sha(raw) == BASE, "Wrong raw image")
    disk = bytearray(raw)
    base = media["OFFSET"]
    root = base + 3940 * 512  # Pinned mtools layout, root at cluster 2.
    for key, payload in replacements.items():
        name, ext = key.split(".")
        short = f"{name:<8}{ext:<3}".encode("ascii")
        matches = [p for p in range(root, root + 512, 32) if raw[p:p+11] == short]
        check(len(matches) == 1, "Missing FAT entry")
        entry = matches[0]
        cluster = struct.unpack_from("<H", raw, entry+20)[0] << 16 | struct.unpack_from("<H", raw, entry+26)[0]
        size = struct.unpack_from("<I", raw, entry+28)[0]
        sectors = (size + 511) // 512
        check((len(payload) + 511) // 512 == sectors, "FAT allocation changed. Use the archived build.")
        start = root + (cluster-2)*512
        stop = start + sectors*512
        check(root+512 <= start < stop <= len(raw), "Invalid FAT extent")
        disk[start:stop] = payload.ljust(stop-start, b"\0")
        struct.pack_into("<I", disk, entry+28, len(payload))
    return disk


def files(raw):
    read = media["v1"]["fat_reader"](raw, media["OFFSET"], int.from_bytes(raw[458:462], "little"))
    return {path: bytes(read(path)) for path in iso["PATHS"]}


def rebuild(raw):
    check(sha(raw) == BASE, "Requires the archived v1.3 IMG")
    original = files(raw)
    dtb = ssd_tree(original["YOGA.DTB"])
    ram = repack(original["INITRD.GZ"], dtb)
    changes = {"YOGA.DTB": dtb, "INITRD.GZ": ram}
    want = {**original, **changes}
    changes["SHA256.TXT"] = "".join(f"{sha(want[key])}  {key}\n" for key in media["NAMES"]).encode()
    disk = replace_files(raw, changes)
    check(files(disk) == {**original, **changes}, "Unexpected EFI volume contents")
    return disk


def save(path, contents):
    with path.open("xb") as f:
        f.write(contents)
    digest = sha(contents)
    check(sha(path.read_bytes()) == digest, "Media readback mismatch")
    with path.with_name(path.name + ".sha256").open("xb") as sums:
        sums.write(f"{digest}  {path.name}\n".encode())
    return digest


def build(source, output, revision):
    check(re.fullmatch(r"[0-9a-f]{40}", revision), "Expected a source commit")
    check(source.is_file() and not source.is_symlink() and source.stat().st_size == 131072000,
          "Expected the regular v1.3 IMG file")
    raw = rebuild(source.read_bytes())
    output.mkdir(exist_ok=False)
    image, optical = (output / (LABEL + ext) for ext in (".img", ".iso"))
    hashes = {image.name: save(image, raw)}
    check(media["verify"](image, mahua=True) == hashes[image.name], "IMG verification failed")
    disk = iso["build"](raw, "ssd-only")
    check(iso["verify"](disk, raw, "ssd-only") == sha(disk), "ISO verification failed")
    hashes[optical.name] = save(optical, disk)
    boot = files(raw)
    hashes.update({k: sha(v) for k, v in boot.items()})
    hashes.update({k: rec[1] for k, rec in entries(boot["INITRD.GZ"]).items()
                   if k.startswith("payload/") or k in ("init", "install-mode")})
    report = dict(commit=revision, variant="ssd-only", base_img_sha256=BASE, sha256=hashes,
                  tests={"dtb-diff": "pass", "payload-comparison": "pass", "media-readback": "pass"},
                  hardware="untested", emulation="not repeated", disabled=list(RADIOS),
                  zlib=zlib.ZLIB_RUNTIME_VERSION)
    with (output / "installer-results.json").open("xb") as stream:
        stream.write((json.dumps(report, indent=2) + "\n").encode())
    print("PCIe5-only image verified. No guest or hardware test performed.", flush=True)
    print(hashes[optical.name], optical)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path, help="archived v1.3 raw IMG")
    parser.add_argument("output", type=Path, help="new output directory")
    parser.add_argument("--revision", required=True, help="source commit of this script")
    args = parser.parse_args()
    try:
        build(args.image, args.output, args.revision)
    except (OSError, KeyError, ValueError, EOFError, struct.error, zlib.error) as exc:
        sys.exit(f"SSD-only build stopped: {exc}")
