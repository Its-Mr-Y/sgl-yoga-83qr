#!/usr/bin/env python3
"""Assemble the Yoga installer in an isolated build directory. No host drive passthrough."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import runpy
import shutil
import subprocess as sp
import sys
import tempfile

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
hw = runpy.run_path(str(TOOLS / "install-kernel.py"))
preview = hw["live"]["preview"]
v1 = hw["v1"]
check, run, sha = (v1[k] for k in ("require", "run", "sha"))
WORK, OUT, SRC = (v1[k] for k in ("WORK", "OUT", "SRC"))
arc = runpy.run_path(str(TOOLS / "installer-archive.py"))
qemu = runpy.run_path(str(TOOLS / "test-install-vm.py"))
PY = [sys.executable, "-B"]
LABEL = "SGL-83QR-v1.3-Xfce-installer"
VM = tuple(k for k in preview["BUILTINS"] if k != "BLK_DEV_RAM") + (
    "VIRTIO_MENU", "VIRTIO_INPUT", "DRM_VIRTIO_GPU", "DRM_VIRTIO_GPU_KMS",
    "FAT_FS", "VFAT_FS", "NLS", "NLS_CODEPAGE_437", "NLS_ISO8859_1", "NLS_UTF8",
    "UNIX98_PTYS", "SYSVIPC", "TMPFS_POSIX_ACL", "EXT4_FS_POSIX_ACL", "FB_DEVICE")


def vm_config(text):
    values = v1["settings"](text)
    for name in VM:
        check(values.get("CONFIG_" + name) == "y", f"Missing installer VM driver {name}")
    check(values.get("CONFIG_BLK_DEV_RAM", "n") == "n", "VM must have only one scratch disk")
    v1["validate_config"](text.replace("CONFIG_VIRTIO_BLK=y\n", ""), virt=True)


def vm_kernel(stage):
    v1["heading"]("Building an isolated ARM64 guest kernel for the Xfce installation test")
    obj = WORK / "install-vm-kernel"
    obj.mkdir(exist_ok=True)
    config = obj / ".config"
    check(not obj.is_symlink() and not config.is_symlink(), "Unexpected VM object directory")
    text = (OUT / "virt.config").read_text()
    v1["validate_config"](text, virt=True)
    config.write_text(text)
    run("bash", SRC / "scripts/config", "--file", config, "--disable", "BLK_DEV_RAM",
        *(word for key in VM for word in ("--enable", key)))
    make = ["make", "-s", "-C", SRC, f"O={obj}", "ARCH=arm64", f"-j{min(8, os.cpu_count() or 2)}"]
    run(*make, "olddefconfig")
    vm_config(config.read_text())
    run(*make, "Image")
    vm_config(config.read_text())
    return Path(shutil.copyfile(obj / "arch/arm64/boot/Image", stage / "virtual-Image"))


def deployed(stage, name, output):
    path = list((WORK / "build").glob(f"tmp*/deploy/images/yoga-83qr/sgl-yoga-{name}"))
    check(len(path) == 1, f"Expected a single deployed {name}")
    src = path[0].resolve(strict=True)
    check(src.parent == path[0].parent.resolve() and src.is_file(), "Unexpected deployment")
    dest = stage / output
    with src.open("rb") as inp, dest.open("xb") as out:
        shutil.copyfileobj(inp, out, 1024**2)
    check(sha(src) == sha(dest), "Deployment copy mismatch")
    return dest


def checked_files(stage):
    desktop = deployed(stage, "desktop-yoga-83qr.ext4", "desktop.ext4")
    tools = deployed(stage, "installer-yoga-83qr.cpio.gz", "tools.cpio.gz")
    check(0 < desktop.stat().st_size <= 1536*1024**2 and desktop.stat().st_size % 1024 == 0,
          "Unexpected desktop size for the RAM installer")
    run("e2fsck", "-fn", desktop)
    run("gzip", "-t", tools)
    record = json.loads((ROOT / "docs/results/v12-build.json").read_text())
    loader, dtb = [OUT / "v12" / name for name in
                   ("BOOTAA64.EFI", "mahua-lenovo-yoga-slim7x.dtb")]
    for path in (loader, dtb):
        check(path.is_file() and not path.is_symlink() and sha(path) == record["sha256"][path.name],
              f"Changed hardware input {path.name}")
    return desktop, tools, loader, dtb


def verify_initrd(path, mode, files):
    records = arc["scan"](path)
    want = hashlib.sha256((mode + "\n").encode()).hexdigest()
    check(records["install-mode"][1] == want, "Installer mode mismatch")
    check(records["init"][1] == sha(TOOLS / "installer-init"), "Wrong installer entry point")
    for name, source in files.items():
        check(records["payload/" + name][1] == sha(source), f"Wrong installer payload {name}")
    return sha(path)


def publish(stage, dest, report, files):
    check(report["tests"] == {"vm-install-and-login": "pass", "efi": "pass"},
          "Installer has not passed both test groups")
    check({p.name for p in files} == {LABEL + ".iso", LABEL + ".img"}, "Unexpected files")
    output = dest / stage.name
    output.mkdir(exist_ok=False)
    for p in files:
        digest = report["sha256"][p.name]
        check(not p.is_symlink() and p.parent == stage and sha(p) == digest, "Changed image")
        target = output / p.name
        part = output / (p.name + ".part")
        with p.open("rb") as src, part.open("xb") as dst:
            shutil.copyfileobj(src, dst, 1024**2)
        check(sha(part) == digest, "Bad installer export")
        part.rename(target)
        with (output / (p.name + ".sha256")).open("xb") as out:
            out.write(f"{digest}  {p.name}\n".encode())
    (output / "installer-results.json").write_text(json.dumps(report, indent=2) + "\n")
    print("Installer output for review", output, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    dest = parser.parse_args().dest
    check(sys.platform == "linux" and platform.machine() == "aarch64" and os.getuid() != 0,
          "Use scripts/next-wsl installer as the normal Linux build user")
    revision = os.environ["SGL_SOURCE_COMMIT"]
    check(re.fullmatch("[a-f0-9]{40}", revision), "Unverified source revision")
    check(shutil.disk_usage(OUT).free >= 14*1024**3, "Need 14 GiB of free Linux space")
    check("virtio-gpu-device" in qemu["supported_devices"](),
          "Need QEMU with virtio-gpu-device for the graphical login test")
    stage = Path(tempfile.mkdtemp(prefix="installer-", dir=OUT))
    print("Private installation rehearsal", stage.name, flush=True)
    report = dict(commit=revision, hardware="untested", tests={}, sha256={},
                  started_utc=datetime.now(timezone.utc).isoformat())
    desktop, tools, loader, dtb = checked_files(stage)
    installed = arc["make_installed"](stage, tools)
    sources = {"system.ext4": desktop, "INITRD.GZ": installed, "BOOTAA64.EFI": loader, "YOGA.DTB": dtb}
    report["sha256"].update({p.name: sha(p) for p in (*sources.values(), tools)})
    v1["heading"]("Building the 12-core 83QR hardware kernel with PCIe5 and NVMe")
    kernel = hw["build"](stage)
    guest = vm_kernel(stage)
    test_ram = arc["make_installer"](stage, tools, desktop, guest, loader, dtb, installed, vm=True)
    verify_initrd(test_ram, "vm", {**sources, "SGL.EFI": guest})
    report["rehearsal"] = qemu["rehearse"](stage, guest, test_ram)
    report["tests"]["vm-install-and-login"] = "pass"
    for p in (*sources.values(), tools):
        check(sha(p) == report["sha256"][p.name], f"Changed {p.name} after VM trial")
    check(sha(kernel) != sha(guest), "Guest kernel cannot be packaged for hardware")
    hw["validate"]((stage / "install.config").read_text())
    v1["heading"]("Packaging the gated physical installer with the tested Xfce root")
    ram = arc["make_installer"](stage, tools, desktop, kernel, loader, dtb, installed)
    report["sha256"][ram.name] = verify_initrd(ram, "yoga", {**sources, "SGL.EFI": kernel})
    img = stage / (LABEL + ".img")
    iso = img.with_suffix(".iso")
    run(*PY, TOOLS / "pack-v11.py", "--mahua", loader, kernel, dtb, ram, img)
    run(*PY, TOOLS / "audit-v12.py", img)
    run(*PY, TOOLS / "make-v12-iso.py", "--installer", img, iso)
    for p in (kernel, stage / "install.config", img, iso):
        report["sha256"][p.name] = sha(p)
    run(*PY, TOOLS / "test-efi-media.py", iso, img)
    report["tests"]["efi"] = "pass"
    report["finished_utc"] = datetime.now(timezone.utc).isoformat()
    publish(stage, dest, report, (img, iso))
    print("Virtual installation, graphical login checks and firmware probes passed.")
    print("Physical NVMe and internal boot remain unverified. No physical disk was modified.")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, OSError, EOFError, sp.SubprocessError) as exc:
        sys.exit(f"Installer build stopped: {exc}")
