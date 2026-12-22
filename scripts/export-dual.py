#!/usr/bin/env python3
"""Extract the separate internal boot tree into a new local staging folder.

Only the boot-only initrd is staged. No firmware, BCD or ESP operation.
"""
from pathlib import Path
import argparse
import json
import runpy


HERE = Path(__file__).resolve().parent
base = runpy.run_path(str(HERE / "build-dual.py"))
restore = runpy.run_path(str(HERE / "restore-installer.py"), init_globals={"CANDIDATE": True})


def export(folder, output):
    hashes = restore["report"](folder)
    doc = json.loads((folder / "candidate-results.json").read_text(encoding="utf-8"))
    raw = restore["join"](folder)
    restore["checked_iso"](raw, hashes)
    expected = doc["internal_boot"]
    actual = base["export_boot"](raw, output)
    if actual != expected:
        raise ValueError("Internal boot files differ from the exact published version")
    print("Verified internal boot staging files only. No system settings changed.")
    for path, digest in actual.items():
        print(digest, path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=HERE.parent / "artifacts")
    parser.add_argument("output", type=Path, help="new staging folder in your working directory")
    args = parser.parse_args()
    export(args.artifacts, args.output)
