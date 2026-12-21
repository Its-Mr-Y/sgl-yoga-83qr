#!/usr/bin/env python3
"""Build and boot isolated SGL payloads with a VM-only kernel. Never use host disks."""
import argparse
from datetime import datetime, timezone
import gzip
import json
import lzma
import os
from pathlib import Path
import platform
import re
import runpy
import shutil
import stat
import subprocess as sp
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "scripts"
v1 = runpy.run_path(str(TOOLS / "build-v1"))
WORK, OUT, SRC = (v1[k] for k in ("WORK", "OUT", "SRC"))
sha, check, run = (v1[k] for k in ("sha", "require", "run"))
BUILTINS = ("VIRTIO", "VIRTIO_MMIO", "VIRTIO_BLK", "BLK_DEV_RAM", "EXT4_FS", "DEVTMPFS_MOUNT",
            "CGROUPS", "FHANDLE", "INOTIFY_USER", "SIGNALFD", "TIMERFD", "EPOLL",
            "EVENTFD", "NET", "UNIX", "TMPFS", "TMPFS_XATTR", "EFI_PARTITION")
DISK_CMD = ("console=ttyAMA0 panic=-1 acpi=off efi=noruntime,debug root=/dev/vda2 "
            "rootfstype=ext4 rootflags=noload ro rootwait=20 init=/sbin/init "
            "systemd.unit=multi-user.target systemd.show_status=yes "
            "systemd.log_target=console systemd.log_color=0")
NAMES = {"rescue": "rescue.cpio.gz", "system": "base.ext4"}
TESTS = {"rescue": b"SGL-83QR: RESCUE-USERSPACE-PASS",
         "system": b"SGL-83QR: SYSTEM-ROOT-PASS"}
PY = [sys.executable, "-B"]
BRD = {"BLK_DEV_RAM_COUNT": "1", "BLK_DEV_RAM_SIZE": "524288"}
RAM_STEPS = (b"RAM-PID1", b"PAYLOAD-PASS", b"RAM-READBACK-PASS", b"RAM-ROOT-RO")


def check_virtual(text, disk_boot=False):
    vm = v1["settings"](text)
    if disk_boot:
        check(vm.get("CONFIG_CMDLINE") == '"' + DISK_CMD + '"' and
              vm.get("CONFIG_CMDLINE_FORCE") == "y", "Unexpected virtual disk command line")
        text = text.replace(DISK_CMD, "").replace("CONFIG_CMDLINE_FORCE=y\n", "")
    for key in BUILTINS:
        check(vm.get("CONFIG_" + key) == "y", f"Missing VM kernel driver {key}")
    for key, value in BRD.items():
        check(vm.get("CONFIG_" + key) == value, f"Unexpected RAM disk setting {key}")
    # Only the separate virtual kernel may have virtio-blk. Apply the rest of
    # the original virtual policy, including PCI and all real storage exclusions.
    v1["validate_config"](text.replace("CONFIG_VIRTIO_BLK=y\n", ""), virt=True)


def virtual_kernel(disk_boot=False):
    obj = WORK / "next-virtual-kernel"
    obj.mkdir(exist_ok=True)
    print("Building separate QEMU kernel with virtio-mmio + ext4", flush=True)
    v1["source"]()
    config = obj / ".config"
    saved = (OUT / "virt.config").read_text()
    v1["validate_config"](saved, virt=True)
    config.write_text(saved)
    # VIRTIO is selected by VIRTIO_MMIO. The v1 hardware object tree is untouched.
    options = ["VIRTIO_MENU", *BUILTINS]
    run("bash", SRC / "scripts/config", "--file", config,
        *(word for key in options for word in ("--enable", key)),
        *(word for key, value in BRD.items() for word in ("--set-val", key, value)))
    if disk_boot:
        run("bash", SRC / "scripts/config", "--file", config, "--set-str", "CMDLINE", DISK_CMD,
            "--disable", "CMDLINE_EXTEND", "--enable", "CMDLINE_FORCE")
    make = ["make", "-s", "-C", SRC, f"O={obj}", "ARCH=arm64", f"-j{min(8, os.cpu_count() or 2)}"]
    run(*make, "olddefconfig")
    check_virtual(config.read_text(), disk_boot)
    run(*make, "Image")
    check_virtual(config.read_text(), disk_boot)
    return obj / "arch/arm64/boot/Image"


def build(target, stage):
    check(target in NAMES, "Unknown payload")
    print("BitBake target", target, flush=True)
    run("kas", "build", ROOT / "kas" / f"yoga-83qr-{target}.yml")
    name = f"sgl-yoga-{target}-yoga-83qr." + NAMES[target].split(".", 1)[1]
    artifacts = list((WORK / "build").glob("tmp*/deploy/images/yoga-83qr/" + name))
    check(len(artifacts) == 1, f"Expected a single {name}")
    path = artifacts[0].resolve(strict=True)
    check(path.is_file() and path.parent == artifacts[0].parent.resolve() and path.stat().st_size,
          "Unexpected deploy path")
    payload = stage / NAMES[target]
    with path.open("rb") as src, payload.open("xb") as dst:
        shutil.copyfileobj(src, dst)
    check(sha(payload) == sha(path), "Deployment copy hash mismatch")
    if target == "rescue":
        run("gzip", "-t", payload)
        runpy.run_path(str(TOOLS / "verify-iso"))["check_initrd"](payload.read_bytes())
    else:
        with payload.open("rb") as stream:
            stream.seek(1024 + 56)
            check(stream.read(2) == b"\x53\xef", "Expected ext filesystem")
        run("e2fsck", "-fn", payload)
    return payload


def command(kernel, mode):
    check(mode in ("rescue", "system", "systemd", "combined", "ram"), "Unknown VM mode")
    qemu = ["qemu-system-aarch64", "-machine", "virt,gic-version=3", "-cpu", "max",
            "-accel", "tcg", "-m", "1536", "-smp", "2", "-nodefaults", "-no-user-config",
            "-display", "none", "-serial", "stdio", "-monitor", "none", "-nic", "none",
            "-no-reboot", "-kernel", str(kernel)]
    args = "console=ttyAMA0 panic=-1"
    if mode == "ram":
        qemu[qemu.index("-m")+1] = "3072"
        qemu += ["-initrd", "vm-ram.cpio.gz"]
        args += (" rdinit=/sgl-ram-check sgl_virt_ram ro systemd.unit=multi-user.target"
                 " systemd.show_status=yes systemd.log_target=console systemd.log_color=0")
    elif mode in ("rescue", "combined"):
        qemu += ["-initrd", "combined.cpio.gz" if mode == "combined" else NAMES["rescue"]]
        args += " rdinit=/init sgl_virt_smoke"
    else:
        # A single private, ordinary file and the VM's own generated device tree.
        qemu += ["-drive", "if=none,id=rootfs,file=base.ext4,format=raw,readonly=on",
                 "-device", "virtio-blk-device,drive=rootfs"]
        args += " root=/dev/vda rootfstype=ext4 rootflags=noload ro rootwait=20"
        if mode == "system":
            args += " init=/usr/sbin/sgl-system-check sgl_virt_system"
        else:
            args += (" init=/sbin/init systemd.unit=multi-user.target systemd.show_status=yes"
                     " systemd.log_target=console systemd.log_color=0")
    return qemu + ["-append", args]


def observed(mode, output):
    clean = re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", output)
    if any(s in clean for s in (b"Kernel panic", b"SYSTEM-ROOT-FAIL", b"PAYLOAD-FAIL", b"Entering emergency mode",
                                b"Failed to mount root", b"Oops:", b"SGL-83QR: RAM-FAIL")):
        raise ValueError(f"Guest error during {mode}")
    if mode == "ram":
        for marker in RAM_STEPS:
            _, sep, clean = clean.partition(b"SGL-83QR: " + marker)
            if not sep:
                return False
        return observed("systemd", clean)
    if mode == "combined":
        return b"SGL-83QR: PAYLOAD-PASS" in clean and TESTS["rescue"] in clean
    if mode == "gpt":
        return (b"EFI stub:" in clean and b" vda: vda1 vda2" in clean
                and b"EXT4-fs (vda2)" in clean and observed("systemd", clean))
    if mode == "systemd":
        return bool(re.search(rb"Reached target [^\r\n]*(?:multi-user\.target|Multi-User System)",
                              clean, re.I))
    return TESTS[mode] in clean


def gpt_command(bios):
    # No -kernel or -initrd. EDK2 must discover the EFI fallback on partition 1.
    return ["qemu-system-aarch64", "-machine", "virt,gic-version=3,acpi=off",
            "-cpu", "neoverse-v1", "-accel", "tcg", "-m", "1536", "-smp", "2",
            "-nodefaults", "-no-user-config", "-display", "none", "-serial", "stdio",
            "-monitor", "none", "-nic", "none", "-no-reboot", "-bios", str(bios),
            "-drive", "if=none,id=sim,file=simulation.raw,format=raw,readonly=on",
            "-device", "virtio-blk-device,drive=sim,bootindex=1"]


def smoke(stage, kernel, mode):
    print(f"Read-only QEMU boot: {mode}", flush=True)
    log = stage / (mode + ".log")
    cmd = gpt_command(kernel) if mode == "gpt" else command(kernel, mode)
    try:
        with log.open("wb") as out, sp.Popen(cmd, cwd=stage,
                stdin=sp.DEVNULL, stdout=out, stderr=sp.STDOUT) as process:
            try:
                end = time.monotonic() + 240
                while time.monotonic() < end and process.poll() is None:
                    if observed(mode, log.read_bytes()):
                        break
                    time.sleep(0.25)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except sp.TimeoutExpired:
                        process.kill()
        check(observed(mode, log.read_bytes()), f"Missing {mode} pass marker")
    except Exception:
        print(log.read_bytes()[-2500:].decode(errors="replace"))
        raise
    print(f"PASS {mode}", flush=True)


def rehearse(payload, stage):
    firmware = list((WORK / "v11-tools/root/usr/share").rglob("QEMU_EFI.fd"))
    check(len(firmware) == 1 and firmware[0].is_file(), "Missing QEMU firmware")
    kernel = virtual_kernel(disk_boot=True)
    model = runpy.run_path(str(TOOLS / "rehearse.py"))
    with tempfile.TemporaryDirectory(dir=stage) as tmp:
        path = Path(tmp)
        layout = model["assemble"](path, kernel, payload)
        print("SIMULATION ONLY", json.dumps(layout), flush=True)
        smoke(path, firmware[0], "gpt")
    return sha(kernel)


def published_copy(dest, directory, name, length, digest):
    """A rebuild may have fresh FAT timestamps. Test only the published bytes."""
    target = directory / name
    for suffix in ("", ".xz"):
        src = dest / (name + suffix)
        if not src.is_file() or src.is_symlink():
            continue
        if not suffix and (src.stat().st_size != length or sha(src) != digest):
            print(name, "differs from release. Looking for verified XZ backup.")
            continue
        try:
            with (lzma.open(src, "rb") if suffix else src.open("rb")) as inp, target.open("xb") as out:
                remaining = length
                while remaining:
                    block = inp.read(min(remaining, 1024**2))
                    check(block, f"Short media input {src.name}")
                    out.write(block)
                    remaining -= len(block)
                check(not inp.read(1), f"Oversized media input {src.name}")
        except (lzma.LZMAError, EOFError) as exc:
            raise ValueError(f"Unreadable backup {src.name}") from exc
        check(sha(target) == digest, f"Unpublished content in {src.name}")
        with (directory / (name + ".sha256")).open("xb") as checksum:
            checksum.write(f"{digest}  {name}\n".encode())
        print("Verified published input", src.name, digest, flush=True)
        return target
    raise ValueError(f"Need the published {name} or {name}.xz in work/")


def media_test(dest, record):
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        name = "SGL-83QR-v1.2.img"
        img = published_copy(dest, folder, name, record["usb_image_bytes"], record["sha256"][name])
        iso = published_copy(dest, folder, "SGL-83QR-v1.2.iso", record["iso_bytes"], record["iso_sha256"])
        run(*PY, TOOLS / "make-v12-iso.py", "--verify", img, iso)
        run(*PY, TOOLS / "test-efi-media.py", iso, img)


def rescue_preview(stage, payload, record, label="rescue"):
    # Reuse the previously verified physical kernel, never the virtual kernel.
    files = [OUT / "v12" / f for f in ("BOOTAA64.EFI", "Image", "mahua-lenovo-yoga-slim7x.dtb")]
    for path in files:
        check(path.is_file() and sha(path) == record["sha256"][path.name], "Changed v1.2 input")
    img = stage / f"SGL-83QR-v1.2-{label}-preview.img"
    iso = img.with_suffix(".iso")
    run(*PY, TOOLS / "pack-v11.py", "--mahua", *files, payload, img)
    run(*PY, TOOLS / "audit-v12.py", img)
    run(*PY, TOOLS / "make-v12-iso.py", img, iso)
    run(*PY, TOOLS / "test-efi-media.py", iso, img)
    return {p.name: sha(p) for p in (img, iso)}


def combined_preview(stage, kernel, report, record):
    join = runpy.run_path(str(TOOLS / "bundle-system.py"))
    rd = stage / NAMES["rescue"]
    base = stage / NAMES["system"]
    check(sha(rd) == report["sha256"][rd.name], "rescue changed after smoke test")
    payload = join["create"](stage, rd, base, report["sha256"][base.name])
    smoke(stage, kernel, "combined")
    return {payload.name: sha(payload), **rescue_preview(stage, payload, record, "combined")}


def ram_archive(archive, digest):
    """Only the VM gets an alternate rdinit. Preserve and recheck the exact root."""
    join = runpy.run_path(str(TOOLS / "bundle-system.py"))
    join["verify"](archive, digest)
    trailer = None
    for name, _, pos, _ in join["walk"](archive):
        check(name != "sgl-ram-check", "VM entry already present")
        if name == "TRAILER!!!":
            trailer = pos
    check(trailer is not None, "Missing archive trailer")
    result = bytearray(archive[:trailer])
    join["record"](result, 0x30000004, stat.S_IFREG | 0o755, "sgl-ram-check",
                   (TOOLS / "ram-init").read_bytes())
    join["record"](result, 0, 0, "TRAILER!!!", b"")
    result += bytes(-len(result) % 512)
    join["verify"](result, digest)
    return result


def boot_ram(stage, kernel, report):
    combined = stage / "combined.cpio.gz"
    check(sha(combined) == report["sha256"][combined.name], "Combined initrd changed")
    archive = ram_archive(gzip.decompress(combined.read_bytes()), report["sha256"]["base.ext4"])
    target = stage / "vm-ram.cpio.gz"
    with target.open("xb") as stream:
        with gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0, compresslevel=2) as out:
            out.write(archive)
    del archive
    smoke(stage, kernel, "ram")
    return sha(target)


def read_preview(dest, name, stage, report):
    """Recheck a previous combined build without rebuilding or repacking the media."""
    check(re.fullmatch(r"preview-[a-z0-9_]{8}", name), "Expected a preview directory name")
    folder = dest / name
    check(folder.is_dir() and not folder.is_symlink(), "Missing preview directory")
    prior = folder / "preview-results.json"
    check(prior.is_file() and not prior.is_symlink(), "Missing preview evidence")
    evidence = json.loads(prior.read_text())
    check(evidence["task"] == "all" and all(evidence["tests"].get(test) == "pass" for test in
          ("rescue-efi", "system-boot", "systemd-multi-user", "virtual-gpt-efi-to-systemd",
           "combined-boot-and-efi")), "Previous combined build is incomplete")
    hashes = evidence["sha256"]
    img = folder / "SGL-83QR-v1.2-combined-preview.img"
    iso = img.with_suffix(".iso")
    for media in (img, iso):
        check(media.is_file() and not media.is_symlink() and sha(media) == hashes[media.name],
              "Different combined media")
    run(*PY, TOOLS / "make-v12-iso.py", "--verify", img, iso)
    optical = runpy.run_path(str(TOOLS / "make-v12-iso.py"))
    data = iso.read_bytes()
    check(optical["sha"](data) == hashes[iso.name], "ISO changed before extraction")
    initrd = stage / "combined.cpio.gz"
    with initrd.open("xb") as out:
        out.write(optical["read_iso"](data)["INITRD.GZ"])
    check(sha(initrd) == hashes[initrd.name], "Unexpected combined initrd")
    report["input_commit"] = evidence["commit"]
    report["input_media"] = {f.name: hashes[f.name] for f in (img, iso)}
    report["sha256"].update({key: hashes[key] for key in (initrd.name, "base.ext4")})


def export_results(stage, dest, report):
    """Export evidence and validated preview media only. No VM disks or guest logs."""
    result = stage / "preview-results.json"
    result.write_text(json.dumps(report, indent=2) + "\n")
    target = dest / stage.name
    target.mkdir(mode=0o700, exist_ok=False)
    shutil.copyfile(result, target / result.name)
    print("Local preview evidence", target / result.name)
    for name, digest in report["sha256"].items():
        if not re.fullmatch(r"SGL-83QR-v1\.2-(?:rescue|combined)-preview\.(?:img|iso)", name):
            continue
        source = stage / name
        check(source.is_file() and not source.is_symlink() and sha(source) == digest,
              "Preview source changed")
        temporary = target / (name + ".part")
        with source.open("rb") as src, temporary.open("xb") as out:
            shutil.copyfileobj(src, out)
        check(sha(temporary) == digest, "Preview copy mismatch")
        temporary.replace(target / name)
        (target / (name + ".sha256")).write_bytes(f"{digest}  {name}\n".encode())
        print("Verified private preview for review", name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=["all", "media", "rescue", "system", "review"])
    parser.add_argument("dest", type=Path)
    parser.add_argument("preview", nargs="?")
    args = parser.parse_args()
    check((args.task == "review") == bool(args.preview), "Only review needs a preview name")
    check(sys.platform == "linux" and platform.machine() == "aarch64" and os.getuid() != 0,
          "Run scripts/next-wsl on the original ARM64 Linux builder")
    revision = os.environ["SGL_SOURCE_COMMIT"]
    record = json.loads((ROOT / "docs/results/v12-build.json").read_text())
    stage = Path(tempfile.mkdtemp(prefix="preview-", dir=OUT))
    report = dict(commit=revision, task=args.task, hardware="untested", tests={}, sha256={},
                  started_utc=datetime.now(timezone.utc).isoformat())
    tests = report["tests"]
    print("Private build directory", stage)

    def attempt(name, fn):
        try:
            value = fn()
            tests[name] = "pass"
            return value if value is not None else True
        except (ValueError, OSError, sp.SubprocessError) as e:
            tests[name] = "failed"
            print("Failed", name, str(e), flush=True)
            return None

    if args.task in ("all", "media", "review"):
        attempt("v12-efi", lambda: media_test(args.dest, record))
    if args.task != "media":
        kernel = attempt("vm-kernel", virtual_kernel)
        if kernel:
            # The later GPT check recompiles the VM kernel for a forced root
            # on vda2. Keep the direct-boot artifact for diskless rescue tests.
            kernel = Path(shutil.copyfile(kernel, stage / "direct-virtual-Image"))
            report["vm_kernel_sha256"] = sha(kernel)
            if args.task == "review" and attempt("read-combined-media", lambda: read_preview(
                    args.dest, args.preview, stage, report)):
                report["ram_vm_initrd_sha256"] = attempt(
                    "ram-to-systemd", lambda: boot_ram(stage, kernel, report))
            for target in NAMES:
                if args.task not in ("all", target):
                    continue
                payload = attempt(target + "-build", lambda: build(target, stage))
                if not payload:
                    continue
                digest = sha(payload)
                report["sha256"][payload.name] = digest
                if attempt(target + "-boot", lambda: smoke(stage, kernel, target)):
                    if target == "system":
                        if attempt("systemd-multi-user", lambda: smoke(stage, kernel, "systemd")):
                            report["gpt_vm_kernel_sha256"] = attempt(
                                "virtual-gpt-efi-to-systemd", lambda: rehearse(payload, stage))
                    else:
                        files = attempt("rescue-efi", lambda: rescue_preview(stage, payload, record))
                        if files:
                            report["sha256"].update(files)
                check(sha(payload) == digest, "Payload changed during VM test")
            if args.task == "all" and all(tests.get(k) == "pass" for k in
                    ("rescue-efi", "systemd-multi-user", "virtual-gpt-efi-to-systemd")):
                merged = attempt("combined-boot-and-efi", lambda: combined_preview(
                    stage, kernel, report, record))
                if merged:
                    report["sha256"].update(merged)
                    report["ram_vm_initrd_sha256"] = attempt(
                        "ram-to-systemd", lambda: boot_ram(stage, kernel, report))
    report["finished_utc"] = datetime.now(timezone.utc).isoformat()
    export_results(stage, args.dest, report)
    print(json.dumps(report, indent=2))
    check(tests and all(v == "pass" for v in tests.values()), "One or more preview checks failed")
    print("Preview tests passed. Hardware boot and installation are still unverified.")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, OSError, sp.SubprocessError) as exc:
        sys.exit(f"Preview stopped: {exc}")
