"""Build device-mapper kernels and the cryptsetup initramfs in the v1.7 cache."""
from pathlib import Path
import json
import os
import re
import runpy
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
base = runpy.run_path(str(HERE / "build-installer.py"))
OUT, run, sha, check = (base[k] for k in ("OUT", "run", "sha", "check"))
CACHE = OUT / "luks-components.json"
IMAGE = "luks-yoga-83qr.cpio.gz"
FILES = ("Image", "virtual-Image", "luks.config", "luks-vm.config", "luks-tools.cpio.gz")
V17 = json.loads((ROOT / "docs/results/v17-build.json").read_text())


def baseline():
    stage = OUT / "full-xrjwebtd"
    for name in ("BOOTAA64.EFI", "YOGA.DTB", "system.ext4", "tools.cpio.gz", "Image", "full.config"):
        path = (OUT / "v12" if name == "BOOTAA64.EFI" else stage) / name
        check(path.is_file() and not path.is_symlink() and sha(path) == V17["sha256"][name],
              f"Missing or changed v1.7 input {name}")
    return stage


def sources():
    files = [HERE / name for name in ("luks-kernel.py", "luks-components.py", "full-kernel.py",
                                      "wifi-kernel.py", "build-v1", "build-installer.py")]
    for tree in ("kernel", "kas", "meta-sgl-lenovo-glymur"):
        files.extend(p for p in (ROOT / tree).rglob("*") if p.is_file())
    return {str(p.relative_to(ROOT)): sha(p) for p in files}


def read():
    check(CACHE.is_file() and not CACHE.is_symlink(), "Build the LUKS components first")
    record = json.loads(CACHE.read_bytes())
    check(re.fullmatch("luks-[a-z0-9_]{8}", record["stage"]), "Invalid cache record")
    stage = OUT / record["stage"]
    check(stage.is_dir() and not stage.is_symlink(), "Invalid cached component directory")
    check(record["sources"] == sources(), "Component sources changed. Run the components build.")
    for name in FILES:
        path = stage / name
        check(path.is_file() and not path.is_symlink() and sha(path) == record["sha256"][name],
              f"Changed component {name}")
    return stage, record


def build():
    baseline()
    if CACHE.exists():
        try:
            stage, _ = read()
            print("PASS existing verified LUKS components", stage.name)
            return
        except (OSError, ValueError, KeyError):
            print("Component cache needs refreshing")
    stage = Path(tempfile.mkdtemp(dir=OUT, prefix="luks-"))
    print("Building the SGL cryptsetup toolset for the early boot environment")
    run("kas", "build", ROOT / "kas/yoga-83qr-luks.yml")
    tools = base["deployed"](stage, IMAGE, "luks-tools.cpio.gz")
    run("gzip", "-t", tools)
    print("Building separate hardware and guest kernels with dm-crypt")
    runpy.run_path(str(HERE / "luks-kernel.py"))["build"](stage)
    record = dict(stage=stage.name, commit=os.environ["SGL_SOURCE_COMMIT"], sources=sources(),
                  sha256={name: sha(stage / name) for name in FILES})
    with tempfile.NamedTemporaryFile("w", dir=OUT, delete=False) as f:
        json.dump(record, f, indent=2, sort_keys=True)
    os.replace(f.name, CACHE)
    read()
    print("PASS verified LUKS components", stage.name)


if __name__ == "__main__":
    build()
