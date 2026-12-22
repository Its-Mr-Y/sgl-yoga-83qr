"""Boot a private copy of the Wi-Fi desktop on a diskless, offline ARM64 VM."""
import gzip
from hashlib import sha256
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess as sp
import sys
import tempfile
import time


HERE = Path(__file__).resolve().parent
trial = runpy.run_path(str(HERE / "rehearse-candidate.py"))
BUILD, VIRTUAL, VIRTUAL_SHA = (trial[k] for k in ("BUILD", "VIRTUAL", "VIRTUAL_SHA"))
check, digest = trial["require"], trial["vm"]["sha"]
arc = runpy.run_path(str(HERE / "installer-archive.py"))
TIMEOUT = 480
MARKERS = ("WIFI-VM-ROOT", "WIFI-VM-NETWORKMANAGER", "GRAPHICAL-LOGIN")

# Only the private initramfs receives these files. No login or account creation.
INIT = b"""#!/bin/sh
set -e
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
mount -t devtmpfs devtmpfs /dev
exec </dev/console >/dev/console 2>&1
mount -t proc proc /proc
read -r args < /proc/cmdline
case " $args " in *" sgl_wifi_vm "*) ;; *) exit 1 ;; esac
mkdir /newroot
mount -t tmpfs -o size=3G,mode=0755 tmpfs /newroot
cp -a /live-root/. /newroot/
(cd /newroot && sha256sum -c /live-checksums >/dev/null)
wants=/newroot/etc/systemd/system/graphical.target.wants
mkdir -p "$wants"
ln -s ../sgl-wifi-vm.service "$wants/sgl-wifi-vm.service"
umount /proc
mount -o move /dev /newroot/dev
echo "SGL-83QR: WIFI-VM-ROOT"
exec switch_root /newroot /sbin/init
"""
UNIT = b"""[Unit]
Description=Check the packaged network daemon and graphical greeter
[Service]
Type=simple
ExecStart=/bin/sh /etc/sgl-wifi-vm
StandardOutput=tty
StandardError=null
TTYPath=/dev/ttyAMA0
"""
PROBE = b"""#!/bin/sh
export LC_ALL=C
tries=0
while [ "$tries" -lt 120 ]; do
    if ! systemctl is-active --quiet NetworkManager.service; then
        failure=DAEMON
    elif [ "$(nmcli -t -f RUNNING general)" != running ]; then
        failure=NMCLI
    elif systemctl is-active --quiet graphical.target &&
         systemctl is-active --quiet lxdm.service && [ -S /tmp/.X11-unix/X0 ] &&
         grep -qE '^(Xorg|X)$' /proc/[0-9]*/comm &&
         grep -q '^lxdm-greeter' /proc/[0-9]*/comm; then
        echo "SGL-83QR: WIFI-VM-NETWORKMANAGER"
        echo "SGL-83QR: GRAPHICAL-LOGIN"
        exit 0
    else
        failure=GREETER
    fi
    tries=$((tries+1))
    sleep 1
done
echo "SGL-83QR: WIFI-VM-FAIL-$failure"
exit 1
"""


def repack(source, target):
    with target.open("xb") as raw, gzip.GzipFile(
            fileobj=raw, filename="", mode="wb", mtime=0, compresslevel=1) as dest:
        records = arc["scan"](source, copy_to=dest)
        check(records["init"][1] == sha256((HERE / "wifi-init").read_bytes()).hexdigest()
              and {"live-checksums", "live-root/usr/bin/nmcli", "live-root/usr/bin/sgl-wifi"}
              <= records.keys(), "Expected the packaged Wi-Fi live desktop")
        del records["init"]
        arc["append"](dest, records, "init", 0o100755, INIT)
        arc["append"](dest, records, "live-root/etc/sgl-wifi-vm", 0o100644, PROBE)
        arc["append"](dest, records, "live-root/etc/systemd/system/sgl-wifi-vm.service", 0o100644, UNIT)
        arc["append"](dest, records, "TRAILER!!!", 0, b"")
        dest.write(bytes(-dest.tell() % 512))
    check(arc["scan"](target) == records, "Private VM archive readback mismatch")


def command():
    return [
        "qemu-system-aarch64", "-no-user-config", "-nodefaults", "-machine", "virt,gic-version=3",
        "-cpu", "max", "-accel", "tcg", "-m", "4096", "-smp", "2", "-no-reboot", "-nic", "none",
        "-display", "none", "-monitor", "none", "-serial", "stdio",
        "-global", "virtio-mmio.force-legacy=off", "-device", "virtio-gpu-device",
        "-kernel", "virtual-Image", "-initrd", "private.cpio.gz",
        "-append", "console=ttyAMA0 panic=-1 rdinit=/init sgl_wifi_vm systemd.unit=graphical.target "
                   "systemd.show_status=no systemd.mask=serial-getty@ttyAMA0.service",
    ]


def observed(output):
    # Never relay guest serial text, QEMU stderr or terminal control codes.
    for code, reason in ((b"DAEMON", "NetworkManager.service inactive"),
                         (b"NMCLI", "nmcli did not report a running daemon"),
                         (b"GREETER", "graphical target or LXDM greeter unavailable")):
        check(b"WIFI-VM-FAIL-" + code not in output, "Wi-Fi VM " + reason)
    check(not re.search(rb"Kernel panic|Oops:|WIFI-VM-FAIL|Entering emergency mode", output, re.I),
          "Wi-Fi VM boot or service check failed")
    lines = iter(output.splitlines())
    return all(b"SGL-83QR: " + name.encode() in lines for name in MARKERS)


def boot(stage):
    log = stage / "serial.log"
    with log.open("xb") as out, sp.Popen(command(), cwd=stage, stdin=sp.DEVNULL,
            stdout=out, stderr=sp.STDOUT) as proc:
        try:
            deadline = time.monotonic() + TIMEOUT
            while True:
                check(log.stat().st_size < 4 * 1024**2, "Wi-Fi VM serial output limit")
                if observed(log.read_bytes()):
                    return
                check(proc.poll() is None, "Wi-Fi VM exited before desktop readiness")
                check(time.monotonic() < deadline, "Wi-Fi VM desktop check timed out")
                time.sleep(0.5)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except sp.TimeoutExpired:
                    proc.kill()


def smoke(initrd: Path):
    check(sys.platform == "linux" and os.geteuid() != 0, "Use an unprivileged Linux account")
    check(BUILD.is_dir() and not BUILD.is_symlink(), "Missing WSL cache")
    check(digest(VIRTUAL) == VIRTUAL_SHA, "Unexpected v1.3 virtual kernel")
    original = digest(initrd)
    print("Checking the packaged desktop in a VM without disks or networking", flush=True)
    with tempfile.TemporaryDirectory(prefix="wifi-vm-", dir=BUILD) as tmp:
        stage = Path(tmp)
        kernel = stage / "virtual-Image"
        shutil.copyfile(VIRTUAL, kernel)
        check(digest(kernel) == VIRTUAL_SHA, "Virtual kernel changed")
        repack(initrd, stage / "private.cpio.gz")
        boot(stage)
    check(digest(initrd) == original, "Hardware initramfs changed during VM check")
    print("PASS offline VM NetworkManager, nmcli and LXDM greeter. Radio untested.", flush=True)
    return {"sha256": {"INITRD.GZ": original, "virtual-Image": VIRTUAL_SHA}, "markers": list(MARKERS)}
