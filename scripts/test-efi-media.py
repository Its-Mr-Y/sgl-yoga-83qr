#!/usr/bin/env python3
"""Opt-in Linux virtual firmware check for the SGL12 hybrid ISO and optional USB image.

Run python3 scripts/test-efi-media.py PATH.iso [PATH.img] on the WSL build host.
The virtual machine stops at the EFI stub's message before ExitBootServices.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import sys
import tempfile
import time


MARKERS = (b"SGL12-A", b"SGL12-B", b"SGL12-C", b"Loaded initrd from command line",
           b"Using DTB from command line", b"Exiting boot services")
ERRORS = (b"SGL12-ERR", b"Exit boot services failed", b"Kernel panic")
ANSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")


def regular(path, suffix):
    if path.suffix.lower() != suffix or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"Expected a regular {suffix} file at {path}")
    return path


def stage_copy(source, directory):
    # Only a private copy with a fixed name enters QEMU's -drive option.
    # Open nonblocking and check the actual descriptor in case the input changed.
    digest = hashlib.sha256()
    fd = os.open(source, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as src:
        info = os.fstat(src.fileno())
        if not stat.S_ISREG(info.st_mode) or not info.st_size:
            raise ValueError("Expected a nonempty regular image file")
        with (directory / "medium.raw").open("xb") as dest:
            while chunk := src.read(1024 * 1024):
                digest.update(chunk)
                dest.write(chunk)
            if dest.tell() != info.st_size:
                raise ValueError("Image size changed during copy")
    return digest.hexdigest()


def command(bios, device):
    cmd = ["qemu-system-aarch64", "-machine", "virt,gic-version=3", "-cpu", "neoverse-v1",
           "-accel", "tcg", "-m", "1536", "-smp", "2", "-nodefaults", "-no-user-config",
           "-display", "none", "-serial", "stdio", "-monitor", "none", "-nic", "none",
           "-no-reboot", "-bios", str(bios)]
    drive = "if=none,id=medium,format=raw,readonly=on,file=medium.raw"
    if device == "optical":
        return cmd + ["-device", "virtio-scsi-pci,id=scsi0", "-drive", drive + ",media=cdrom",
                      "-device", "scsi-cd,bus=scsi0.0,drive=medium,bootindex=1"]
    if device == "usb":
        return cmd + ["-device", "qemu-xhci,id=xhci", "-drive", drive,
                      "-device", "usb-storage,bus=xhci.0,drive=medium,bootindex=1"]
    raise ValueError("Unknown media type")


def observed(data):
    clean = ANSI.sub(b"", data)
    for error in ERRORS:
        if error in clean:
            raise ValueError(f"Virtual EFI failure ({error.decode()})")
    pos = 0
    for count, marker in enumerate(MARKERS):
        start = clean.find(marker, pos)
        if start == -1:
            return count
        pos = start + len(marker)
    return len(MARKERS)


def probe(directory, bios, device):
    """Capture only the guest serial stream. Never persist private firmware logs."""
    with tempfile.TemporaryDirectory(dir=directory) as logs:
        trace = Path(logs) / "serial"
        with trace.open("wb") as out, sp.Popen(command(bios, device), cwd=directory,
                                             stdin=sp.DEVNULL, stdout=out) as proc:
            try:
                # The graphical installer also contains a full compressed desktop.
                medium = directory / "medium.raw"
                large = medium.is_file() and medium.stat().st_size > 128 * 1024**2
                deadline = time.monotonic() + (360 if large else 75)
                printed = 0
                while time.monotonic() < deadline:
                    count = observed(trace.read_bytes())
                    for marker in MARKERS[printed:count]:
                        print(device, marker.decode(), flush=True)
                    printed = count
                    if count == len(MARKERS) or proc.poll() is not None:
                        break
                    time.sleep(0.05)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except sp.TimeoutExpired:
                        proc.kill()
        count = observed(trace.read_bytes())
        if count != len(MARKERS):
            raise ValueError(f"{device} saw {count}/6 markers, missing {MARKERS[count].decode()}")


def inputs(iso, img):
    # Each mode is tried in a separate VM with exactly one read-only drive.
    plans = [(regular(iso, ".iso"), ("optical", "usb"))]
    if img is not None:
        plans.append((regular(img, ".img"), ("usb",)))
    return plans


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", type=Path)
    parser.add_argument("img", nargs="?", type=Path)
    args = parser.parse_args()
    if sys.platform != "linux" or os.geteuid() == 0:
        parser.error("Use an unprivileged Linux or WSL 2 account")
    plans = inputs(args.iso, args.img)
    work = Path(os.environ.get("SGL_WORK_DIR", Path.home() / "sgl-83qr-build"))
    firmware = list((work / "v11-tools/root/usr/share").rglob("QEMU_EFI.fd"))
    if len(firmware) != 1 or not firmware[0].is_file():
        parser.error("Expected one cached QEMU_EFI.fd under the v1.2 build directory")
    bios = firmware[0].resolve()
    failures = []
    for source, modes in plans:
        with tempfile.TemporaryDirectory() as tmp:
            digest = stage_copy(source, Path(tmp))
            print(source.name, "SHA-256", digest, flush=True)
            for device in modes:
                try:
                    probe(Path(tmp), bios, device)
                except ValueError as exc:
                    failures.append(f"{source.name} {device} failed ({exc})")
    if failures:
        raise ValueError("\n".join(failures))
    print("All virtual EFI markers observed. ExitBootServices completion, SGL startup and "
          "physical Yoga boot remain unverified by this check.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, sp.SubprocessError) as exc:
        sys.exit(str(exc))
