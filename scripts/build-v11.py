#!/usr/bin/env python3
"""ARM64 Ubuntu incremental build and read-only emulated USB firmware test."""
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
import time

ROOT = Path(__file__).resolve().parents[1]
v1 = runpy.run_path(str(ROOT / "scripts/build-v1"))
WORK, OLD, OBJ = v1["WORK"], v1["OUT"], v1["OBJ"]
sha, require, heading, run = (v1[k] for k in ("sha", "require", "heading", "run"))
DTB = v1["DTS"] + ".dtb"
PACK = ROOT / "scripts/pack-v11.py"
MAHUA = sys.argv[1:] == ["--mahua"]
VERSION = "v12" if MAHUA else "v11"
IMAGE = "SGL-83QR-v1.2.img" if MAHUA else "SGL-83QR-v1.1.img"
EARLY = ("efi=noruntime,debug earlycon=efifb " + ("keep_bootcon " if MAHUA else "") +
         "ignore_loglevel printk.time=1")
TAG = b"SGL12" if MAHUA else b"SGL11"
MARKS = (TAG+b"-A", TAG+b"-B", TAG+b"-C", b"Loaded initrd from command line",
         b"Using DTB from command line", b"Exiting boot services")


def debug_kernel(stage):
    heading("Verify v1 inputs and rebuild the diagnostic kernel")
    record = json.loads((ROOT / "docs/results/v1-build.json").read_text())
    local = json.loads((OLD / "build.json").read_text())
    require(local["qemu_initramfs"] == "pass" and local["layers"] == record["layers"],
            "Missing v1 userspace baseline or wrong layer revisions")
    for name in ("sgl.cpio.gz", DTB, "yoga.config"):
        require(sha(OLD / name) == local["sha256"][name], f"Changed cached {name}")
        if local["commit"] == record["commit"]:
            require(sha(OLD / name) == record["sha256"][name], f"Wrong v1 baseline for {name}")
    v1["source"]()
    text = (OLD / "yoga.config").read_text()
    v1["validate_config"](text)
    config = OBJ / ".config"
    config.write_text(text.replace('efi=noruntime"', EARLY + '"'))
    run("bash", v1["SRC"] / "scripts/config", "--file", config,
        "--enable", "SERIAL_AMBA_PL011", "--enable", "SERIAL_AMBA_PL011_CONSOLE")
    v1["make"]("olddefconfig")
    def audit():
        text = config.read_text()
        options = v1["settings"](text)
        require(EARLY in options["CONFIG_CMDLINE"] and options.get("CONFIG_EFI_EARLYCON") == "y",
                "EFI early console configuration failed")
        v1["validate_config"](text.replace(EARLY, "efi=noruntime"))
    audit()
    v1["make"]("Image", "qcom/" + DTB)
    audit()
    boot = OBJ / "arch/arm64/boot"
    require(sha(boot / "dts/qcom" / DTB) == sha(OLD / DTB), "Board DTB changed")
    shutil.copyfile(config, stage / (VERSION + ".config"))
    shutil.copyfile(boot / "Image", stage / "Image")
    return local


def prerequisites():
    heading("Prepare local GNU-EFI and virtual firmware from the Ubuntu package index")
    packages = WORK / "v11-tools"
    packages.mkdir(exist_ok=True)
    versions = {}
    for name in ("gnu-efi", "qemu-efi-aarch64"):
        cached = list(packages.glob(name + "_*.deb"))
        if not cached:
            run("apt-get", "download", name, cwd=packages)
            cached = list(packages.glob(name + "_*.deb"))
        require(len(cached) == 1, f"Expected one cached package for {name}")
        versions[name] = v1["capture"]("dpkg-deb", "-f", cached[0], "Version")
        run("dpkg-deb", "-x", cached[0], packages / "root")
    print(versions)
    return packages / "root/usr", versions


def loader(stage, usr):
    heading("Build the AArch64 removable-media loader")
    inc = usr / "include/efi"
    crt = next((usr / "lib").rglob("crt0-efi-aarch64.o"))
    script = next((usr / "lib").rglob("elf_aarch64_efi.lds"))
    lib = next((usr / "lib").rglob("libefi.a")).parent
    run("gcc", "-std=gnu11", "-O2", "-Wall", "-Wextra", "-ffreestanding", "-fshort-wchar",
        "-fno-stack-protector", "-fno-stack-check", "-fPIE", "-fno-strict-aliasing",
        "-fno-asynchronous-unwind-tables", "-mgeneral-regs-only", "-I", inc, "-I", inc / "aarch64",
        "-I", inc / "protocol", *(["-DSGL_MAHUA"] if MAHUA else []),
        "-c", ROOT / "efi/probe.c", "-o", "probe.o", cwd=stage)
    run("ld", "-nostdlib", "--no-undefined", "-z", "common-page-size=4096",
        "-z", "max-page-size=4096", "-z", "norelro", "-z", "nocombreloc", "-shared",
        "-Bsymbolic", "-T", script, "-L", lib, "-L", crt.parent, crt, "probe.o", "-lefi",
        "-lgnuefi", v1["capture"]("gcc", "-print-libgcc-file-name"), "-o", "probe.so", cwd=stage)
    fmt = "efi-app-aarch64" if "pei-aarch64" in v1["capture"]("objdump", "-i") else "binary"
    run("objcopy", "-j", ".text", "-j", ".sdata", "-j", ".data", "-j", ".dynamic",
        "-j", ".rodata", "-j", ".rel*", "-j", ".areloc", "-O", fmt,
        "probe.so", "BOOTAA64.EFI", cwd=stage)
    run("file", "BOOTAA64.EFI", cwd=stage)


def milestones(log):
    clean = re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", log)
    pos = 0
    seen = []
    for mark in MARKS:
        start = clean.find(mark, pos)
        if start < 0:
            break
        seen.append(mark.decode())
        pos = start + len(mark)
    return seen


def firmware_test(stage, usr):
    # Test only the EFI stage. Stop at the stub's handoff message. QEMU virt
    # does not emulate Glymur hardware and cannot validate the Yoga device tree.
    heading("Check the exact image through virtual USB, UEFI and Linux EFI stub")
    bios = next((usr / "share").rglob("QEMU_EFI.fd"))
    log = stage / "uefi.log"
    # The Ubuntu 26.04 firmware stalled before BDS with "-cpu max" (LP 2167864).
    # This CPU model applies only to the firmware test.
    command = ["qemu-system-aarch64", "-machine", "virt,gic-version=3", "-cpu", "neoverse-v1",
               "-accel", "tcg", "-m", "1536", "-smp", "2", "-nodefaults", "-display", "none",
               "-serial", "stdio", "-monitor", "none", "-nic", "none", "-no-reboot",
               "-bios", bios, "-device", "qemu-xhci,id=xhci",
               "-drive", f"if=none,file={IMAGE},id=stick,format=raw,readonly=on",
               "-device", "usb-storage,bus=xhci.0,drive=stick,bootindex=1"]
    with log.open("wb") as stream, sp.Popen(command, cwd=stage, stdin=sp.DEVNULL,
                                           stdout=stream, stderr=sp.STDOUT) as proc:
        try:
            deadline = time.monotonic() + 75
            printed = 0
            while time.monotonic() < deadline:
                data = log.read_bytes()
                marks = milestones(data)
                for marker in marks[printed:]:
                    print("Virtual EFI observed", marker)
                printed = len(marks)
                if printed == len(MARKS) or TAG+b"-ERR" in data or proc.poll() is not None:
                    break
                time.sleep(0.1)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except sp.TimeoutExpired:
                    proc.kill()
    data = log.read_bytes()
    print(re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", data[-3000:]).decode(errors="replace"))
    seen = milestones(data)
    require(len(seen) == len(MARKS) and TAG+b"-ERR" not in data and b"Exit boot services failed" not in data,
            f"Virtual firmware handoff incomplete. Observed {seen}")
    return seen


def main():
    require(not sys.argv[1:] or MAHUA, "Expected no argument for v1.1 or --mahua for v1.2")
    require(platform.machine() == "aarch64" and os.getuid() != 0, "Use an ARM64 Linux user account")
    usr, versions = prerequisites()
    out = OLD / VERSION
    out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        stage = Path(tmp)
        loader(stage, usr)
        local = debug_kernel(stage)
        board = OLD / DTB
        pack = [sys.executable, "-B", PACK]
        extra = []
        if MAHUA:
            variant = runpy.run_path(str(ROOT / "scripts/mahua.py"))
            board = variant["build"](v1, stage)
            extra = [board.name, board.with_suffix(".dts").name]
            pack.append("--mahua")
        inputs = [stage / "BOOTAA64.EFI", stage / "Image", board, OLD / "sgl.cpio.gz"]
        image = stage / IMAGE
        run(sys.executable, "-B", ROOT / "tests/test_v11.py")
        run(*pack, *inputs, image)
        seen = firmware_test(stage, usr)
        run(*pack, "--verify", image)
        config = VERSION + ".config"
        manifest = VERSION + "-build.json"
        report = dict(v1_commit=local["commit"], packages=versions, qemu_cpu="neoverse-v1",
                      qemu_usb_efi_markers=seen, hardware="untested",
                      sha256={p.name: sha(p) for p in inputs + [image, stage / config]})
        if MAHUA:
            report.update(board="83QR X2E-80-100", soc="qcom,mahua", cpu_clusters=[6, 6],
                          keep_bootcon=True, generated_dts_sha256=sha(board.with_suffix(".dts")))
        (stage / manifest).write_text(json.dumps(report, indent=2) + "\n")
        for name in (IMAGE, IMAGE + ".sha256", manifest, "BOOTAA64.EFI", "Image",
                     config, "uefi.log", *extra):
            (stage / name).replace(out / name)
    print("Virtual USB EFI handoff markers passed. Physical Yoga test still pending.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.CalledProcessError) as e:
        sys.exit(f"{VERSION} build stopped: {e}")
