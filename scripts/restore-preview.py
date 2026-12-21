#!/usr/bin/env python3
"""Reassemble a GitHub preview archive into a new regular file. No device access."""
import argparse
from hashlib import sha256
import json
import lzma
from pathlib import Path
import sys


def restore(folder, output, variant, kind):
    if variant not in ("combined", "rescue") or kind not in ("iso", "img"):
        raise ValueError("Unknown preview format")
    name = f"SGL-83QR-v1.2-{variant}-preview.{kind}"
    record = json.loads((folder / "preview-results.json").read_text())
    key = "combined-boot-and-efi" if variant == "combined" else "rescue-efi"
    if record["tests"][key] != "pass":
        raise ValueError("No successful test for this image")
    expected = record["sha256"][name]
    path = output / name
    archive = name + ".xz"
    names = [archive] if variant == "rescue" else [f"{archive}.{i:03d}" for i in range(1, 4)]
    parts = [folder / part for part in names]
    if any(not p.is_file() or p.is_symlink() or not 0 < p.stat().st_size <= 10*1024**2 for p in parts):
        raise ValueError("Missing or invalid archive part")
    data = b"".join(p.read_bytes() for p in parts)
    manifest = (folder / (archive + ".sha256")).read_text().split()
    if manifest != [sha256(data).hexdigest(), archive]:
        raise ValueError("Archive checksum mismatch")
    decompressor = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=256*1024**2)
    image = decompressor.decompress(data, max_length=128*1024**2)
    if not decompressor.eof or decompressor.unused_data or sha256(image).hexdigest() != expected:
        raise ValueError("Image checksum mismatch or unexpected size")
    with path.open("xb") as out:
        out.write(image)
    if sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError("Readback mismatch")
    print(expected, path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=["rescue", "combined"], default="combined", nargs="?")
    parser.add_argument("kind", choices=["iso", "img"], default="iso", nargs="?")
    args = parser.parse_args()
    try:
        restore(Path(__file__).resolve().parents[1] / "artifacts", Path.cwd(), args.variant, args.kind)
    except (OSError, KeyError, ValueError, lzma.LZMAError) as exc:
        sys.exit(f"Restore failed: {exc}")
