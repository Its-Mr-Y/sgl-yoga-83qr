"""Build the v1.3 RAM-only hardware kernel from the verified Mahua configuration."""
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy


TOOLS = Path(__file__).resolve().parent
preview = runpy.run_path(str(TOOLS / "test-next.py"))
v1 = preview["v1"]
check, run = v1["require"], v1["run"]
WORK, OUT, SRC = (v1[k] for k in ("WORK", "OUT", "SRC"))
RECORD = TOOLS.parent / "docs/results/v12-build.json"
BUILTINS = tuple(k for k in preview["BUILTINS"] if not k.startswith("VIRTIO"))
BRD = preview["BRD"]
V1_CMD = v1["settings"]((v1["CFG"] / "yoga83qr.cfg").read_text())["CONFIG_CMDLINE"]
EARLY = "efi=noruntime,debug earlycon=efifb keep_bootcon ignore_loglevel printk.time=1"
V12_CMD = json.loads(V1_CMD).replace("efi=noruntime", EARLY)
LIVE_CMD = (V12_CMD + " ro systemd.unit=multi-user.target systemd.show_status=yes"
            " systemd.log_target=console systemd.log_color=0")


def validate(text, live=True):
    """Check the complete forced command line before reusing the v1 hardware policy."""
    values = v1["settings"](text)
    cmd = 'CONFIG_CMDLINE="' + (LIVE_CMD if live else V12_CMD) + '"'
    check([s for s in text.splitlines() if s.startswith("CONFIG_CMDLINE=")] == [cmd],
          "Unexpected hardware kernel command line")
    v1["validate_config"](text.replace(cmd, "CONFIG_CMDLINE=" + V1_CMD))
    for key in ("EFI_EARLYCON", "SERIAL_AMBA_PL011", "SERIAL_AMBA_PL011_CONSOLE"):
        check(values.get("CONFIG_" + key) == "y", f"Missing v1.2 console setting {key}")
    if live:
        for key in BUILTINS:
            check(values.get("CONFIG_" + key) == "y", f"Missing live kernel driver {key}")
        for key, value in BRD.items():
            check(values.get("CONFIG_" + key) == value, f"Unexpected RAM disk setting {key}")


def build(stage):
    """Use the existing ARM64 build cache. Keep published and VM artifacts untouched."""
    stage = Path(stage)
    check(stage.is_dir() and not stage.is_symlink(), "Expected a private staging directory")
    image, saved = stage / "Image", stage / "live.config"
    check(not any(os.path.lexists(p) for p in (image, saved)), "Live kernel output already exists")
    original = OUT / "v12/v12.config"
    check(original.is_file() and not original.is_symlink(), "Missing original v1.2 config")
    data = original.read_bytes()
    expected = json.loads(RECORD.read_text())["sha256"]["v12.config"]
    check(sha256(data).hexdigest() == expected, "Published v1.2 kernel config hash mismatch")
    validate(data.decode(), live=False)
    check((WORK / "linux-7.4.tar.xz").is_file() and SRC.is_dir(), "Missing cached v1 source")
    v1["source"]()
    obj = WORK / "live-yoga-kernel"
    obj.mkdir(exist_ok=True)
    config = obj / ".config"
    check(not obj.is_symlink() and not config.is_symlink(), "Unexpected kernel build paths")
    config.write_bytes(data)
    run("bash", SRC / "scripts/config", "--file", config,
        *(word for k in BUILTINS for word in ("--enable", k)),
        *(word for k, value in BRD.items() for word in ("--set-val", k, value)),
        "--set-str", "CMDLINE", LIVE_CMD)
    jobs = min(8, os.cpu_count() or 2)
    make = ["make", "-s", "-C", SRC, f"O={obj}", "ARCH=arm64", f"-j{jobs}"]
    run(*make, "olddefconfig")
    resolved = config.read_bytes()
    validate(resolved.decode())
    run(*make, "Image")
    final = config.read_bytes()
    validate(final.decode())
    check(final == resolved, "Kernel config changed during compilation")
    kernel = (obj / "arch/arm64/boot/Image").read_bytes()
    runpy.run_path(str(TOOLS / "verify-iso"))["check_linux"](kernel)
    check((LIVE_CMD + "\0").encode("utf-16le") in kernel, "Missing live EFI command line")
    with saved.open("xb") as stream:
        stream.write(final)
    with image.open("xb") as stream:
        stream.write(kernel)
    return image
