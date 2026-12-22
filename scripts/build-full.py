#!/usr/bin/env python3
"""Build and rehearse the v1.7 whole-SSD Xfce installer in an unprivileged workspace."""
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
wifi = runpy.run_path(str(HERE / "build-wifi.py"))
parts, base, check, sha, file_sha, run = (wifi[k] for k in ("parts", "base", "check", "sha", "file_sha", "run"))
iso, arc = base["iso"], base["arc"]
full = runpy.run_path(str(HERE / "full-kernel.py"))
trial = runpy.run_path(str(HERE / "rehearse-candidate.py"))
LABEL = "SGL-83QR-v1.7-Xfce-full-ERASE-SSD"
OUT = parts["OUT"]


def confirm_archive(path, early, profile, payload=None):
    records = arc["scan"](path)
    expected = {"sgl-full-v17": sha(b"full-v17\n")}
    expected.update({key: sha(data) for key, data in early.items()})
    if profile == "disk":
        check(payload is None and "install-mode" not in records and "payload" not in records
              and not any(k.startswith("payload/") for k in records), "Installer content on disk boot")
        expected["init"] = file_sha(HERE / "disk-init")
    else:
        check(profile in ("vm", "yoga") and payload and set(payload) ==
              {"SGL.EFI", "YOGA.DTB", "INITRD.GZ", "system.ext4", "BOOTAA64.EFI"}, "Wrong profile")
        expected.update({"payload/" + n: file_sha(p) for n, p in payload.items()})
        expected["install-mode"] = sha((profile + "\n").encode())
        expected["init"] = file_sha(HERE / "installer-init")
        expected["fs-block-size"] = sha(b"4096\n")
        check((expected["payload/SGL.EFI"] == trial["VIRTUAL_SHA"]) == (profile == "vm"),
              "Wrong EFI kernel for installation profile")
    for name, digest in expected.items():
        check(name in records and records[name][1] == digest, f"Wrong {profile} archive member {name}")
    return file_sha(path)


def rehearse(stage, tools, payload, early):
    vm = runpy.run_path(str(HERE / "test-install-vm.py"))
    virtual = trial["VIRTUAL"]
    check(vm["sha"](virtual) == trial["VIRTUAL_SHA"], "Unexpected VM kernel")
    guest = stage / "virtual-Image"
    with virtual.open("rb") as src, guest.open("xb") as dst:
        shutil.copyfileobj(src, dst)
    check(vm["sha"](guest) == trial["VIRTUAL_SHA"], "Staged VM kernel changed")
    test = {**payload, "SGL.EFI": guest}
    initrd = arc["make_installer"](stage, tools, test["system.ext4"], guest,
                                  test["BOOTAA64.EFI"], test["YOGA.DTB"], test["INITRD.GZ"], vm=True)
    confirm_archive(initrd, early, "vm", test)
    previous = vm["MARKERS"]["disk"]
    vm["MARKERS"]["disk"] = (*previous[:-1], rb"SGL-83QR: NETWORKMANAGER-ACTIVE\b", previous[-1])
    result = vm["rehearse"](stage, guest, initrd)
    result["markers"].insert(-1, "NETWORKMANAGER-ACTIVE")
    return result


def build(dest):
    check(sys.platform == "linux" and os.geteuid() != 0, "Use the regular ARM64 Linux build account")
    revision = os.environ["SGL_SOURCE_COMMIT"]
    check(re.fullmatch("[0-9a-f]{40}", revision), "Expected source commit")
    check(shutil.disk_usage(OUT).free >= 14 * 1024**3, "Need 14 GiB free in Linux")
    components, record = parts["read"]()
    original_tools, loader, board = wifi["baseline"]()
    stage = Path(tempfile.mkdtemp(prefix="full-", dir=OUT))
    print("Building v1.7 on the Linux filesystem. Only the VM gets a disposable disk.")
    dtb = stage / "YOGA.DTB"
    dtb.write_bytes(full["board"](board.read_bytes()))
    print("Validating desktop and staging WCN7850 firmware")
    root = runpy.run_path(str(HERE / "full-root.py"))
    desktop, tools, early = root["build"](stage, components, original_tools)
    check(iso["WIFI_BOARD"] in early and wifi["archive"]["REGDB"].issubset(early), "Missing firmware")
    installed = arc["make_installed"](stage, tools)
    confirm_archive(installed, early, "disk")
    print("Compiling the ARM64 kernel with PCIe4 Wi-Fi and PCIe5 storage")
    kernel = full["build"](stage, components)
    payload = {"BOOTAA64.EFI": loader, "SGL.EFI": kernel, "YOGA.DTB": dtb, "INITRD.GZ": installed,
               "system.ext4": desktop}
    before = {k: file_sha(v) for k, v in payload.items()}
    vm = rehearse(stage, tools, payload, early)
    check(before == {k: file_sha(v) for k, v in payload.items()}, "Payload changed during VM test")
    initrd = arc["make_installer"](stage, tools, desktop, kernel, loader, dtb, installed)
    confirm_archive(initrd, early, "yoga", payload)
    image, optical = (stage / (LABEL + ext) for ext in (".img", ".iso"))
    print("Verifying production image, manual confirmation mode and payload checksums")
    iso["media"]["build"]([loader, kernel, dtb, initrd], image, mahua=True)
    raw = image.read_bytes()
    disk = iso["build"](raw, "full")
    digest = iso["verify"](disk, raw, "full")
    check(base["save"](optical, disk) == digest, "ISO checksum mismatch")
    del raw, disk
    run(sys.executable, "-B", HERE / "test-efi-media.py", optical, image)
    hashes = {p.name: file_sha(p) for p in (*payload.values(), tools, initrd, stage / "full.config", image)}
    hashes[optical.name] = digest
    report = dict(commit=revision, components_commit=record["commit"], sha256=hashes, rehearsal=vm,
                  hardware="untested", linux_firmware=wifi["fw"]["REVISION"],
                  tests={"vm_install_and_login": "pass", "iso_fat": "pass", "efi_stub": "pass"},
                  finished_utc=datetime.now(timezone.utc).isoformat())
    output = dest / stage.name
    output.mkdir(exist_ok=False)
    check(base["save"](output / optical.name, optical.read_bytes()) == digest, "Bad ISO export")
    with (output / "full-results.json").open("x", newline="\n") as out:
        out.write(json.dumps(report, indent=2) + "\n")
    print("PASS whole-SSD installer rehearsal and EFI checks. Actual hardware remains untested.")
    print(output / optical.name, digest)
    print("WARNING. Installation with this ISO erases Windows, WSL and the entire SSD.")


if __name__ == "__main__":
    build(Path(sys.argv[1]))
