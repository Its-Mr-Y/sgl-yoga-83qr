"""Compile in WSL and record inputs so packaging cannot select stale components."""
from pathlib import Path
import json
import os
import re
import runpy
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
kernel = runpy.run_path(str(HERE / "wifi-kernel.py"))
install = runpy.run_path(str(HERE / "build-installer.py"))
OUT, check, sha, run = (install[k] for k in ("OUT", "check", "sha", "run"))
CACHE = OUT / "wifi-components.json"
KERNEL = ("Image", "wifi.config")
TAR = "wifi.tar.gz"


def sources():
    names = ("wifi-kernel.py", "install-kernel.py", "live-kernel.py", "build-v1")
    files = [HERE / n for n in names]
    for tree in ("kernel", "kas", "meta-sgl-lenovo-glymur"):
        files.extend(p for p in (ROOT / tree).rglob("*") if p.is_file())
    return {str(p.relative_to(ROOT)): sha(p) for p in files}


def read(desktop=True):
    check(CACHE.is_file() and not CACHE.is_symlink(), "Run the components build first")
    record = json.loads(CACHE.read_bytes())
    check(re.fullmatch("wifi-[a-z0-9_]{8}", record["stage"]), "Invalid stage")
    stage = OUT / record["stage"]
    check(stage.is_dir() and not stage.is_symlink(), "Missing component stage")
    check(record["sources"] == sources(), "Component inputs changed. Rebuild components.")
    for name in (*KERNEL, TAR) if desktop else KERNEL:
        path = stage / name
        check(path.is_file() and not path.is_symlink() and sha(path) == record["sha256"].get(name),
              f"Missing or changed component {name}")
    kernel["validate"]((stage / "wifi.config").read_text())
    check(kernel["embedded_config"]((stage / "Image").read_bytes()) ==
          (stage / "wifi.config").read_bytes(), "Wrong kernel configuration")
    return stage, record


def save(record):
    with tempfile.NamedTemporaryFile("w", dir=OUT, delete=False) as stream:
        json.dump(record, stream, indent=2, sort_keys=True)
    os.replace(stream.name, CACHE)


def build(desktop):
    if CACHE.exists():
        try:
            stage, _ = read(desktop)
            print("Reusing verified Wi-Fi components", stage.name)
            return
        except (ValueError, RuntimeError, SystemExit) as exc:
            print("Refreshing components", exc)
    stage = Path(tempfile.mkdtemp(dir=OUT, prefix="wifi-"))
    print("Building the storage-disabled ARM64 kernel", stage.name)
    kernel["build"](stage)
    record = dict(stage=stage.name, commit=os.environ["SGL_SOURCE_COMMIT"], sources=sources(),
                  sha256={n: sha(stage / n) for n in KERNEL})
    save(record)
    if desktop:
        print("Building SGL Xfce with NetworkManager and the wireless tools")
        run("kas", "build", ROOT / "kas/yoga-83qr-wifi.yml")
        archive = install["deployed"](stage, "wifi-yoga-83qr.tar.gz", TAR)
        run("gzip", "-t", archive)
        record["sha256"][TAR] = sha(archive)
        save(record)
    read(desktop)
    print("PASS verified Wi-Fi components", stage.name)


if __name__ == "__main__":
    build(sys.argv[1] != "kernel")
