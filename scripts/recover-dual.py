#!/usr/bin/env python3
"""Reproduce the dual-boot ISO from the archived input. No devices or EFI access."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tempfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
WANT = "d16ecca8a556b3e4aa1ed116ffaae887b1878cd83f0d28415fc09d6c13969e49"
EXPECTED_RAW = "240df53b7313149e82a90b669bc672d1c09240ae9b1080f1e3223bb018ba6c13"
PART = 8 * 1024 * 1024


def main():
    report = json.loads((ROOT / "docs/results/v15-build.json").read_text(encoding="utf-8"))
    for file, expected in report["sources"].items():
        if sha256((HERE / file).read_bytes()).hexdigest() != expected:
            raise SystemExit("Source differs from v1.5. Check that Git kept LF line endings.")
    inputs = ROOT / "rebuild-input"
    parts = sorted(inputs.glob("base.*"))
    if [p.name for p in parts] != [f"base.{n:03d}" for n in range(1, 17)]:
        raise SystemExit("Missing one or more required inputs")
    work = ROOT / "work"
    work.mkdir(exist_ok=True)
    output = work / "candidate"
    if output.exists() or output.is_symlink():
        raise SystemExit("Use a fresh checkout. A candidate already exists.")
    builder = runpy.run_path(str(HERE / "build-dual.py"))
    with tempfile.TemporaryDirectory(prefix="dual-", dir=work) as td:
        stage = Path(td)
        source = stage / "input.bin"
        with source.open("xb") as f:
            for i, path in enumerate(parts):
                if path.is_symlink() or not path.is_file() or path.stat().st_size != (PART if i < 15 else 5 * 1024**2):
                    raise SystemExit("Unexpected rebuild input")
                f.write(path.read_bytes())
        if sha256(source.read_bytes()).hexdigest() != report["base_img_sha256"]:
            raise SystemExit("Input checksum mismatch")
        candidate = stage / "candidate"
        builder["build"](source, candidate)
        results = json.loads((candidate / "candidate-results.json").read_text(encoding="utf-8"))
        if results["internal_boot"] != report["internal_boot"]:
            raise SystemExit("Boot payload differs. Check Python and zlib versions.")
        for suffix, expected in ((".iso", WANT), (".img", EXPECTED_RAW)):
            file = candidate / (builder["NAME"] + suffix)
            if sha256(file.read_bytes()).hexdigest() != expected:
                raise SystemExit("Image differs. Check Python and zlib versions.")
        if output.exists() or output.is_symlink():
            raise SystemExit("Output appeared during recovery")
        candidate.rename(output)
    print("Verified v1.5 dual-boot image under work/candidate. No disk setup performed.")


if __name__ == "__main__":
    main()
