#!/usr/bin/env python3
"""Add the hardware drivers in kernel/hardware.txt to the recorded v1.8 LUKS kernel.

hw-kernel.py CONFIG yoga|vm   CONFIG is luks.config, or /proc/config.gz unpacked on the Yoga.
Nothing is installed. Results go under $SGL_WORK_DIR/hw-yoga and hw-vm.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
v1 = runpy.run_path(str(HERE / "build-v1"))
WORK, SRC, check, run = (v1[k] for k in ("WORK", "SRC", "require", "run"))
RECORD = HERE.parent / "docs/results/v18-build.json"
def _read_symbols(path: Path) -> tuple[str, ...]:
    return tuple(
        s.strip() for s in path.read_text().splitlines()
        if s.strip() and not s.strip().startswith("#")
    )


ADD = tuple(dict.fromkeys((
    *_read_symbols(HERE.parent / "kernel/hardware.txt"),
    *_read_symbols(HERE.parent / "kernel/usbc-dock.txt"),
)))
# Selected or defaulted by the additions. A silent dependency change must stop the build.
SELECTED = ("SCSI_COMMON", "BT_HCIUART_SERDEV", "BT_QCA", "QCOM_MDT_LOADER", "QCOM_PDR_HELPERS",
            "ARM_SCMI_CPUFREQ")
# Loadable modules and hardware this machine lacks or does not need.
OFF = ("MODULES", "USB_GADGET", "USB_DWC3_DUAL_ROLE", "USB_DWC3_GADGET", "USB4",
       "PCI_ENDPOINT", "SCSI_UFSHCD", "ATA", "QCOM_QSEECOM", "EFIVAR_FS", "BLK_DEV_MD")
VM = ("SERIAL_AMBA_PL011", "SERIAL_AMBA_PL011_CONSOLE", "VIRTIO_MENU", "VIRTIO_MMIO", "VIRTIO_BLK",
      "PCI_HOST_GENERIC", "USB_PCI", "USB_XHCI_PCI")


def patch_source():
    """Apply kernel/patches to the unpacked tree once. A patch that no longer fits stops the build."""
    for patch in sorted((HERE.parent / "kernel/patches").glob("*.patch")):
        marker = SRC / f".applied-{sha256(patch.read_bytes()).hexdigest()}"
        if not marker.exists():
            run("patch", "-p1", "--forward", "--fuzz=0", "-d", SRC, "-i", patch)
            marker.touch()


def validate(text, base, virtual=False):
    old, new = v1["settings"](base), v1["settings"](text)
    check("m" not in new.values(), "Loadable modules are forbidden")
    for key in ADD + SELECTED + (VM if virtual else ()):
        check(new.get("CONFIG_" + key) == "y", f"Missing built-in {key}")
    for key in OFF:
        check(new.get("CONFIG_" + key, "n") == "n", f"Unexpected driver {key}")
    lost = sorted(k for k, v in old.items() if v == "y" and new.get(k) != "y")
    check(not [k for k in lost if not (virtual and k == "CONFIG_CMDLINE_FORCE")],
          f"v1.8 settings lost {lost}")
    if not virtual:
        check(new["CONFIG_CMDLINE"] == old["CONFIG_CMDLINE"], "Command line changed")
        check(not any(new.get("CONFIG_" + k) == "y" for k in ("VIRTIO_BLK", "USB_PCI")),
              "Virtual driver in the Yoga kernel")


def build(source, virtual):
    base = source.read_text()
    digest = sha256(base.encode()).hexdigest()
    check(digest == json.loads(RECORD.read_text())["sha256"]["luks.config"], "Not the v1.8 config")
    v1["source"]()
    patch_source()
    obj = WORK / ("hw-vm" if virtual else "hw-yoga")
    obj.mkdir(parents=True, exist_ok=True)
    config = obj / ".config"
    config.write_text(base)
    words = [w for k in ADD + (VM if virtual else ()) for w in ("--enable", k)]
    words += [w for k in OFF for w in ("--disable", k)]
    if virtual:
        words += ["--disable", "CMDLINE_FORCE", "--set-str", "CMDLINE", ""]
    run("bash", SRC / "scripts/config", "--file", config, *words)
    jobs = int(os.environ.get("SGL_JOBS", os.cpu_count() or 2))
    make = ["make", "-s", "-C", SRC, f"O={obj}", "ARCH=arm64", f"-j{jobs}"]
    run(*make, "olddefconfig")
    text = config.read_text()
    validate(text, base, virtual)
    run(*make, "Image")
    check(config.read_text() == text, "Kernel config changed during compilation")
    image = obj / "arch/arm64/boot/Image"
    if not virtual:
        command = v1["settings"](text)["CONFIG_CMDLINE"].strip('"')
        check((command + "\0").encode("utf-16le") in image.read_bytes(), "Wrong EFI command line")
    print("PASS", image, sha256(image.read_bytes()).hexdigest(), flush=True)


if __name__ == "__main__":
    check(len(sys.argv) == 3 and sys.argv[2] in ("yoga", "vm"), __doc__)
    build(Path(sys.argv[1]), sys.argv[2] == "vm")
