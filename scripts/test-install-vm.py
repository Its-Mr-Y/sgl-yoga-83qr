"""Exercise the installer in a disposable ARM64 VM, then cold boot its disk root.

The only disk is created here. No physical devices, firmware, network or host
filesystem shares enter the guest. The second guest uses direct kernel boot
from files read back from the ESP, so it does not exercise a UEFI bootloader.
"""
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess as sp
import sys
import tempfile
import time


DISK = "private.raw"
DISK_BYTES = 16 * 1024**3
ESP_OFFSET = 1024**2
DEVICES = ("virtio-gpu-device", "virtio-keyboard-device", "virtio-tablet-device")
CONSOLE = "console=ttyAMA0 panic=-1 rdinit=/init"
ARGS = {
    "install": CONSOLE + " sgl_virt_install",
    "disk": CONSOLE + " sgl_virt_disk systemd.show_status=yes systemd.log_target=console"
                      " systemd.log_color=0 systemd.unit=graphical.target",
}
MARKERS = {
    "install": (rb"SGL-83QR: INSTALL-PASS\b", rb"reboot: Power down\b"),
    "disk": (rb"SGL-83QR: DISK-ROOT-PASS\b",
             rb"Reached target [^\n\r]*(?:multi-user\.target|Multi-User System)\b",
             rb"Reached target [^\n\r]*(?:graphical\.target|Graphical Interface)\b",
             rb"SGL-83QR: GRAPHICAL-LOGIN(?=[\r\n]|$)"),
}
FAILURE = re.compile(rb"INSTALL-FAIL|DISK-ROOT-FAIL|SGL-83QR: [A-Z0-9-]*FAIL|Kernel panic|Oops:|reboot: Restarting system|"
                     rb"Entering emergency mode|Failed to mount root|"
                     rb"Failed to start [^\n\r]*(?:LXDM|LXDE Display Manager|display-manager)",
                     re.I)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(path):
    require(path.is_absolute() and stat.S_ISREG(path.lstat().st_mode) and path.stat().st_size,
            f"Expected a nonempty regular input file for {path.name}")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024**2), b""):
            digest.update(chunk)
    return digest.hexdigest()


def supported_devices():
    # Non-PCI transports work with the VM kernel's virtio-mmio controller.
    result = sp.run(["qemu-system-aarch64", "-machine", "virt", "-no-user-config",
                     "-nodefaults", "-nic", "none", "-display", "none", "-device", "help"],
                    stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT, check=True, timeout=20)
    found = [d for d in DEVICES if f'name "{d}"'.encode() in result.stdout]
    for missing in set(DEVICES) - set(found):
        print("QEMU does not advertise", missing)
    return found


def command(mode, kernel, initrd, devices):
    require(mode in ARGS and set(devices) <= set(DEVICES), "Invalid VM profile")
    return [
        "qemu-system-aarch64", "-machine", "virt,gic-version=3", "-cpu", "max",
        "-accel", "tcg", "-m", "4096", "-smp", "2", "-no-user-config", "-nodefaults",
        "-display", "none", "-serial", "stdio", "-monitor", "none", "-nic", "none",
        "-no-reboot", "-kernel", str(kernel), "-initrd", str(initrd),
        # The GPU and input drivers require modern virtio (VERSION_1).
        "-global", "virtio-mmio.force-legacy=off",
        "-drive", f"if=none,id=vm,file={DISK},format=raw,readonly=off",
        "-device", "virtio-blk-device,drive=vm",
        *(part for name in devices for part in ("-device", name)),
        "-append", ARGS[mode],
    ]


def observed(mode, output):
    clean = re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", output)
    failed = FAILURE.search(clean)
    if failed:
        raise ValueError(f"{mode} guest error: {failed.group().decode(errors='replace')}")
    for marker in MARKERS[mode]:
        match = re.search(marker, clean, re.I)
        if not match:
            return False
        clean = clean[match.end():]
    return True


def boot(directory, mode, kernel, initrd, devices):
    print("Isolated installation rehearsal", mode, flush=True)
    log = directory / (mode + ".log")
    try:
        with log.open("xb") as out, sp.Popen(command(mode, kernel, initrd, devices),
                cwd=directory, stdin=sp.DEVNULL, stdout=out, stderr=sp.STDOUT) as proc:
            try:
                start = last = time.monotonic()
                end = start + 600
                while proc.poll() is None:
                    output = log.read_bytes()
                    if observed(mode, output) and mode == "disk":
                        break
                    now = time.monotonic()
                    if now - last >= 20:
                        lines = output.splitlines()
                        line = lines[-1][:160].decode(errors="replace") if lines else "waiting for serial"
                        print(f"Guest {mode} +{int(now-start)}s   {line}", flush=True)
                        last = now
                    require(time.monotonic() < end, f"{mode} guest timed out")
                    time.sleep(0.25)
                if mode == "install":
                    # Never infer success from the installer marker alone. Let
                    # the guest sync its own filesystems and power off normally.
                    require(proc.returncode == 0, "Installer did not exit cleanly")
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except sp.TimeoutExpired:
                        proc.kill()
        require(observed(mode, log.read_bytes()), f"Missing {mode} guest milestones")
    except Exception:
        if log.exists():
            print(log.read_bytes()[-3000:].decode(errors="replace"), flush=True)
        raise
    print("PASS", mode, flush=True)


def readback(directory, expected):
    """Read the actual ESP at 1 MiB without a host mount or loop device."""
    files = []
    for name in ("SGL.EFI", "INITRD.GZ"):
        target = directory / name
        require(not os.path.lexists(target), "Unexpected existing readback")
        sp.run(["mcopy", "-i", f"{DISK}@@{ESP_OFFSET}", f"::/{name}", name],
               cwd=directory, check=True, stdin=sp.DEVNULL, timeout=120)
        require(sha(target) == expected[name], f"ESP readback mismatch for {name}")
        files.append(target)
    return files


def disk_identity(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == DISK_BYTES,
            "Expected an exclusive 16 GiB virtual disk")
    return info.st_dev, info.st_ino


def rehearse(stage, kernel, initrd):
    """Install to a fresh file and return only guest milestones and file hashes."""
    require(sys.platform == "linux" and os.geteuid() != 0, "Use a regular Linux account")
    stage, kernel, initrd = map(Path, (stage, kernel, initrd))
    require(stage.is_absolute() and stage.is_dir() and not stage.is_symlink(),
            "Expected an absolute staging directory")
    expected = {"SGL.EFI": sha(kernel), "INITRD.GZ": sha(stage / "installed.cpio.gz")}
    installer_sha = sha(initrd)
    devices = supported_devices()
    with tempfile.TemporaryDirectory(prefix="installation-", dir=stage) as tmp:
        directory = Path(tmp)
        disk = directory / DISK
        with disk.open("xb") as out:
            out.truncate(DISK_BYTES)
        identity = disk_identity(disk)
        boot(directory, "install", kernel, initrd, devices)
        require(disk_identity(disk) == identity, "Virtual disk changed during installation")
        installed_kernel, installed_initrd = readback(directory, expected)
        require(disk_identity(disk) == identity, "Virtual disk changed during readback")
        boot(directory, "disk", installed_kernel, installed_initrd, devices)
    return {"sha256": {"installer_initrd": installer_sha, **expected},
            "markers": ["INSTALL-PASS", "reboot: Power down", "ESP-READBACK-PASS",
                        "DISK-ROOT-PASS", "multi-user.target", "graphical.target", "GRAPHICAL-LOGIN"]}
