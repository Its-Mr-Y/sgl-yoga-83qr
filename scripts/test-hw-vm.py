#!/usr/bin/env python3
"""Unlock a disposable LUKS2 disk in QEMU with and without USB drives attached.

test-hw-vm.py VM_IMAGE V18_INITRD NEW_INITRD
Uses only files in a temporary directory. The phrase is random and never printed.
The virtual kernel shares the new driver set but not the Yoga hardware.
"""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import runpy
import secrets
import select
import subprocess as sp
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
boot = runpy.run_path(str(HERE / "hw-boot.py"))
check, append = boot["check"], boot["append"]
PROOF = "usb-readback-ok"
FORMAT = """#!/bin/sh
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
mount -t devtmpfs devtmpfs /dev; exec </dev/console >/dev/console 2>&1
mount -t proc proc /proc; mount -t sysfs sysfs /sys; mkdir -p /run/cryptsetup
bad() { echo "VMTEST: FORMAT-FAIL $1"; poweroff -f; }
P='@PHRASE@'
# virtio-mmio disks can appear in either order. Only the target has partitions.
n=0; until [ -b /dev/vda2 ] || [ -b /dev/vdb2 ]; do n=$((n + 1)); [ $n -lt 20 ] || bad disks; sleep 1; done
if [ -b /dev/vda2 ]; then target=/dev/vda2 source=/dev/vdb; else target=/dev/vdb2 source=/dev/vda; fi
printf %s "$P" | cryptsetup luksFormat --batch-mode --type luks2 --pbkdf pbkdf2 \
  --pbkdf-force-iterations 1000 --key-file - $target || bad format
printf %s "$P" | cryptsetup open --type luks2 --key-file - $target sglroot || bad open
dm=$(ls -d /sys/block/dm-*); dd if=$source of=/dev/${dm##*/} bs=1M || bad copy
sync; cryptsetup close sglroot || bad close
echo "VMTEST: FORMAT-PASS"; poweroff -f
"""
GUEST = """#!/bin/sh
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
mount -t proc proc /proc; mount -t sysfs sysfs /sys
echo "VMTEST: ROOT-PASS"
if grep -q sgl_vm_usb /proc/cmdline; then
  mkdir -p /run/u; sleep 3
  for d in sda sdb; do
    mount -t vfat -o ro /dev/$d /run/u && grep -qx @PROOF@ /run/u/PROOF.TXT &&
      echo "VMTEST: USB-PASS $d $(basename $(readlink -f /sys/block/$d/device/../../../driver))"
    umount /run/u
  done
fi
ls -d /sys/class/bluetooth /sys/bus/rpmsg /sys/class/remoteproc && echo "VMTEST: CLASSES-PASS"
grep -q exfat /proc/filesystems && grep -q ntfs3 /proc/filesystems && echo "VMTEST: FS-PASS"
sync; poweroff -f
"""


def qemu(kernel, initrd, args, extra=()):
    return ["qemu-system-aarch64", "-machine", "virt,gic-version=3", "-cpu", "max",
            "-accel", "kvm", "-accel", "tcg", "-m", "1536", "-smp", "2", "-no-user-config", "-nodefaults",
            "-display", "none", "-serial", "stdio", "-monitor", "none", "-nic", "none", "-no-reboot",
            "-kernel", str(kernel), "-initrd", str(initrd), *extra,
            "-append", "console=ttyAMA0 panic=-1 rdinit=/init " + args]


def guest(cmd, phrase, limit=170):
    out, answered, end = b"", 0, time.monotonic() + limit
    with sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT, bufsize=0) as proc:
        try:
            while time.monotonic() < end:
                if select.select([proc.stdout], [], [], 0.5)[0]:
                    data = os.read(proc.stdout.fileno(), 65536)
                    if not data:
                        break
                    out += data
                if out.count(b"Enter passphrase") > answered and answered < 1:
                    answered += 1
                    time.sleep(0.5)
                    proc.stdin.write(phrase.encode() + b"\n")
            else:
                raise ValueError("Guest timed out\n" + out[-1500:].decode(errors="replace"))
        finally:
            if proc.poll() is None:
                proc.kill()
    check(phrase.encode() not in out, "Guest echoed the phrase")
    check(b"Kernel panic" not in out, "Kernel panic\n" + out[-1500:].decode(errors="replace"))
    return out


def prepare(tmp, kernel, initrd, phrase):
    tree = tmp / "tree"
    tree.mkdir()
    raw = sp.run(["gzip", "-dc", initrd], stdout=sp.PIPE, check=True).stdout
    sp.run(["cpio", "-idm", "--quiet"], cwd=tree, input=raw, check=True, stderr=sp.DEVNULL)
    (tree / "etc/sgl-83qr-installed").write_text("SGL83QR-v18-luks\n")
    (tree / "usr/lib/os-release").write_text("ID=sgl\n")
    for name in ("sbin", "usr/sbin/init", "usr/lib/systemd/systemd"):
        path = tree / name
        if name == "sbin":
            check(os.readlink(path) == "usr/sbin", "Unexpected sbin")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
    (tree / "usr/sbin/init").symlink_to("../lib/systemd/systemd")
    test = tree / "usr/lib/systemd/systemd"
    test.write_text(GUEST.replace("@PROOF@", PROOF))
    test.chmod(0o755)
    root = tmp / "root.raw"
    sp.run(["mke2fs", "-q", "-t", "ext4", "-d", tree, root, "256M"], check=True)
    disk = tmp / "disk.raw"
    with disk.open("wb") as f:
        f.truncate(16 * 1024**3)
    sp.run(["sgdisk", "-n", "1:2048:+1G", "-c", "1:SGL83QR-ESP", "-t", "1:ef00",
            "-n", "2:2099200:0", "-c", "2:SGL83QR-ROOT", disk], check=True, stdout=sp.DEVNULL)
    for n in "12":
        stick = tmp / f"usb{n}.raw"
        sp.run(["mformat", "-C", "-i", stick, "-T", "131072", "::"], check=True)
        (tmp / "PROOF.TXT").write_text(PROOF + "\n")
        sp.run(["mcopy", "-i", stick, tmp / "PROOF.TXT", "::PROOF.TXT"], check=True)
    fmt = tmp / "format.gz"
    fmt.write_bytes(append(initrd.read_bytes(), [("init", 0o100755, FORMAT.replace("@PHRASE@", phrase).encode())]))
    out = guest(qemu(kernel, fmt, "", ("-drive", f"if=none,id=a,file={disk},format=raw",
                "-device", "virtio-blk-device,drive=a", "-drive", f"if=none,id=b,file={root},format=raw,readonly=on",
                "-device", "virtio-blk-device,drive=b")), phrase)
    check(b"VMTEST: FORMAT-PASS" in out, "Format failed\n" + out[-2000:].decode(errors="replace"))
    print("PASS disposable LUKS2 disk", flush=True)
    return disk


def case(tmp, disk, kernel, name, initrd, usb, want, phrase):
    # snapshot=on: writes go to a private temporary overlay, so cases can run together.
    extra = ["-drive", f"if=none,id=a,file={disk},format=raw,snapshot=on", "-device", "virtio-blk-device,drive=a"]
    if usb:
        extra += ["-device", "qemu-xhci,id=x",
                  "-drive", f"if=none,id=u1,file={tmp}/usb1.raw,format=raw,readonly=on",
                  "-device", "usb-storage,bus=x.0,drive=u1",
                  "-drive", f"if=none,id=u2,file={tmp}/usb2.raw,format=raw,readonly=on",
                  "-device", "usb-uas,bus=x.0,id=uas", "-device", "scsi-hd,bus=uas.0,drive=u2"]
    out = guest(qemu(kernel, initrd, "sgl_virt_disk" + (" sgl_vm_usb" if usb else ""), extra), phrase)
    text = out.decode(errors="replace")
    seen = set(re.findall(r"(?:VMTEST|SGL-83QR): ([A-Z-]+(?: [a-z0-9-]+)*)", text))
    missing = [w for w in want if not any(s.startswith(w) for s in seen)]
    check(not missing, f"{name}: missing {missing}, saw {sorted(seen)}\n{text[-1500:]}")
    print("PASS", name, sorted(seen), flush=True)


def main(kernel, old, new):
    phrase = secrets.token_hex(12)
    good = ("LUKS-OPEN", "DISK-ROOT-PASS", "ROOT-PASS", "CLASSES-PASS", "FS-PASS")
    with tempfile.TemporaryDirectory(dir=os.environ.get("SGL_WORK_DIR", HERE.parent / "work")) as d:
        tmp = Path(d)
        disk = prepare(tmp, kernel, old, phrase)
        cases = [("v1.8 unlock with USB drives (expected failure)", old, True, ("DISK-FAIL",)),
                 ("new unlock with USB drives", new, True, good + ("USB-PASS sda", "USB-PASS sdb")),
                 ("new unlock without USB", new, False, good)]
        with ThreadPoolExecutor(3) as pool:
            jobs = [pool.submit(case, tmp, disk, kernel, *c, phrase) for c in cases]
            for job in jobs:
                job.result()


if __name__ == "__main__":
    check(len(sys.argv) == 4, __doc__)
    main(*(Path(p).resolve() for p in sys.argv[1:]))
