#!/usr/bin/env python3
"""Stage and rehearse a LUKS2 whole-SSD installer using only regular host files."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
archive = runpy.run_path(str(HERE / "luks-archive.py"))
arc, parts, check, root = (archive[k] for k in ("arc", "parts", "check", "root"))
OUT, run, sha = (parts[k] for k in ("OUT", "run", "sha"))
base = runpy.run_path(str(HERE / "ssd-only.py"))
iso = base["iso"]
LABEL = "SGL-83QR-v1.8-Xfce-LUKS2-ERASE-SSD"


def installer(stage, tools, init, files, vm):
    check(type(vm) is bool and tuple(files) == archive["PAYLOAD"], "Invalid payload")
    check(sha(files["SGL.EFI"]) == sha(stage / ("virtual-Image" if vm else "Image")),
          "Incorrect kernel for installer")
    target = stage / ("vm-installer.cpio.gz" if vm else "installer.cpio.gz")
    arc["build"](target, tools, init, files, vm)
    entries = archive["boot_archive"](target.read_bytes(), False)
    check(entries["install-mode"][1] == archive["sha"](b"vm\n" if vm else b"yoga\n"),
          "Incorrect installer mode")
    for key, path in files.items():
        check(entries["payload/" + key][1] == sha(path), f"Wrong payload {key}")
    return target


def copy(source, target, digest):
    check(source.is_file() and not source.is_symlink(), "Unexpected source")
    with source.open("rb") as src, target.open("xb") as dst:
        shutil.copyfileobj(src, dst, 1024**2)
    check(sha(target) == digest, f"Staging failed for {source.name}")
    return target


def build(dest):
    check(sys.platform == "linux" and os.geteuid() != 0, "Use the regular Linux build account")
    revision = os.environ["SGL_SOURCE_COMMIT"]
    check(re.fullmatch("[a-f0-9]{40}", revision), "Invalid source revision")
    check(shutil.disk_usage(OUT).free > 14 * 1024**3, "Need 14 GiB of Linux build space")
    v17 = parts["baseline"]()
    components, record = parts["read"]()
    stage = Path(tempfile.mkdtemp(prefix="encrypted-", dir=OUT))
    print("Preparing v1.8 encrypted-root media in the Linux cache")
    loader = OUT / "v12/BOOTAA64.EFI"
    board = v17 / "YOGA.DTB"
    images = []
    for name, config, virtual in (("Image", "luks.config", False), ("virtual-Image", "luks-vm.config", True)):
        image = copy(components / name, stage / name, record["sha256"][name])
        conf = (components / config).read_bytes()
        archive["kernel"]["validate"](conf.decode(), virtual)
        archive["kernel"]["check_image"](image.read_bytes(), conf, virtual)
        images.append(image)
    hardware, guest = images
    check(sha(hardware) != sha(guest), "Hardware and virtual kernels must differ")
    init = stage / "luks-installer-init"
    init.write_bytes(archive["compose"]())
    run("sh", "-n", init)
    run("sh", "-n", HERE / "luks-disk-init")
    print("Building the Xfce desktop with installed cryptsetup maintenance tools")
    run("kas", "build", HERE.parent / "kas/yoga-83qr-luks-desktop.yml")
    parts["base"]["deployed"](stage, "luks-desktop-yoga-83qr.tar.gz", "wifi.tar.gz")
    desktop, tools, early = root["build"](stage, stage, components / "luks-tools.cpio.gz", encrypted=True)
    installed = arc["build"](stage / "installed.cpio.gz", tools, "luks-disk-init")
    disk_entries = archive["boot_archive"](installed.read_bytes(), True)
    for name, data in early.items():
        check(disk_entries[name][1] == archive["sha"](data), "Installed firmware mismatch")
    content = {"BOOTAA64.EFI": loader, "SGL.EFI": hardware, "YOGA.DTB": board,
               "INITRD.GZ": installed, "system.ext4": desktop}
    snapshot = {k: sha(v) for k, v in content.items()}
    test = installer(stage, tools, init, {**content, "SGL.EFI": guest}, True)
    vm = runpy.run_path(str(HERE / "test-luks-vm.py"))
    report = vm["rehearse"](stage, guest, test)
    check({k: sha(v) for k, v in content.items()} == snapshot, "Inputs changed during rehearsal")
    check({"TRIAL-DISK-BLANK", "LUKS2-HEADER", "LUKS-OPEN", "DISK-ROOT-PASS",
           "NETWORKMANAGER-ACTIVE", "GRAPHICAL-LOGIN"} <= set(report["markers"]), "Incomplete rehearsal")
    print("Checking gated hardware installer and both firmware boot paths")
    ram = installer(stage, tools, init, content, False)
    image = stage / (LABEL + ".img")
    optical = stage / (LABEL + ".iso")
    iso["media"]["build"]([loader, hardware, board, ram], image, mahua=True)
    raw = image.read_bytes()
    disk = iso["build"](raw, "luks")
    digest = iso["verify"](disk, raw, "luks")
    check(base["save"](optical, disk) == digest, "Bad ISO checksum")
    del raw, disk
    run(sys.executable, "-B", HERE / "test-efi-media.py", optical, image)
    hashes = {**record["sha256"], **{p.name: sha(p) for p in (*content.values(), tools, ram, image)}}
    hashes[optical.name] = digest
    results = dict(commit=revision, components_commit=record["commit"], sha256=hashes, rehearsal=report,
                   hardware="untested", linux_firmware=parts["V17"]["linux_firmware"],
                   tests={"trial_ssd_unchanged": "pass", "vm_luks2_install": "pass",
                          "vm_unlock_and_login": "pass", "iso_fat": "pass", "efi_stub": "pass"},
                   finished_utc=datetime.now(timezone.utc).isoformat())
    output = dest / stage.name
    output.mkdir(exist_ok=False)
    check(base["save"](output / optical.name, optical.read_bytes()) == digest, "Export mismatch")
    with (output / "luks-results.json").open("x", newline="\n") as out:
        out.write(json.dumps(results, indent=2) + "\n")
    print("PASS encrypted VM install, unlock, graphical greeter and virtual EFI. Yoga untested.")
    print(output / optical.name, digest)
    print("T tests in RAM. Installation erases the entire SSD, including Windows and WSL.")


if __name__ == "__main__":
    build(Path(sys.argv[1]))
