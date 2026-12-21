"""Build the Mahua PCIe/NVMe kernel for the installer and installed system."""
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy


TOOLS = Path(__file__).resolve().parent
live = runpy.run_path(str(TOOLS / "live-kernel.py"))
v1 = live["v1"]
check, run = v1["require"], v1["run"]
WORK, OUT, SRC = (v1[k] for k in ("WORK", "OUT", "SRC"))
RECORD = live["RECORD"]
INSTALL_CMD = (live["V12_CMD"] + " systemd.unit=graphical.target systemd.show_status=yes"
               " systemd.log_target=console systemd.log_color=0")

# Only these four entries in kernel/disabled-symbols.txt change. The Yoga DTB
# maps the SSD to PCIe5, the Gen5 x4 QMP PHY, GIC ITS and the PCIe SMMUv3.
EXCEPTIONS = ("PCI", "PCIE_QCOM", "BLK_DEV_NVME", "NVME_CORE")
BUILTINS = tuple(k for k in live["BUILTINS"] if k != "BLK_DEV_RAM") + (
    "DMI", "DMIID",  # Firmware identity at /sys/class/dmi/id/product_name.
    "PCI", "PCI_MSI", "PCIE_QCOM", "PHY_QCOM_QMP_PCIE", "BLK_DEV_NVME",
    "MSDOS_PARTITION", "VFAT_FS", "NLS", "NLS_CODEPAGE_437", "NLS_ISO8859_1", "NLS_UTF8",
    "FB_DEVICE", "UNIX98_PTYS", "SYSVIPC", "TMPFS_POSIX_ACL", "EXT4_FS_POSIX_ACL",
)
# Check Kconfig's implicit selections too. The display uses firmware scanout
# with shared-memory buffers, suitable for a software compositor.
SELECTED = (
    "BLOCK", "NVME_CORE", "PCI_DOMAINS_GENERIC", "ARM_GIC_V3_ITS", "PCI_HOST_COMMON",
    "PCIE_DW_HOST", "PCIE_QCOM_COMMON", "PCI_PWRCTRL_GENERIC", "PM_OPP", "FAT_FS",
    "DRM_KMS_HELPER", "DRM_GEM_SHMEM_HELPER", "DRM_SYSFB_HELPER", "FB_CORE",
)
# Re-enabling PCI exposes defaults such as USB_PCI and an unrelated QMP PHY.
# Leave the existing network stack in place. No Wi-Fi driver or firmware is added.
DISABLED = (
    "NVME_MULTIPATH", "NVME_FABRICS", "NVME_TARGET", "BLK_DEV_RAM", "USB_PCI",
    "PCI_ENDPOINT", "PCI_HOST_GENERIC", "PCI_PWRCTRL_TC9563", "HOTPLUG_PCI",
    "PHY_QCOM_QMP_PCIE_8996", "PHY_QCOM_QMP_PCIE_MULTIPHY", "VFIO_PCI", "VIRTIO_PCI",
    "DRM_VIRTIO_GPU", "DRM_AMDGPU", "DRM_NOUVEAU", "DRM_I915",
)


def validate(text):
    """Retain the hardware policy and reject virtual, live or fixed-root commands."""
    values = v1["settings"](text)
    lines = text.splitlines()
    check(len(values) == sum(s.startswith("CONFIG_") for s in lines),
          "Duplicate kernel configuration setting")
    check(values.get("CONFIG_CMDLINE") == f'"{INSTALL_CMD}"', "Unexpected installer command line")
    for key in BUILTINS + SELECTED:
        check(values.get("CONFIG_" + key) == "y", f"Missing installer built-in {key}")
    for key in DISABLED:
        check(values.get("CONFIG_" + key, "n") == "n", f"Unexpected installer driver {key}")
    # Remove precisely the four checked assignments before running every
    # original v1.2 check, including the console, storage and firmware bans.
    allowed = {f"CONFIG_{key}=y" for key in EXCEPTIONS}
    baseline = "\n".join(s for s in lines if s not in allowed)
    live["validate"](baseline.replace(INSTALL_CMD, live["V12_CMD"]), live=False)


def build(stage):
    """Compile in a dedicated object tree without modifying the RAM-only kernels."""
    stage = Path(stage)
    check(stage.is_dir() and not stage.is_symlink(), "Expected a private staging directory")
    image, saved = stage / "Image", stage / "install.config"
    check(not any(os.path.lexists(p) for p in (image, saved)), "Installer kernel output already exists")
    original = OUT / "v12/v12.config"
    check(original.is_file() and not original.is_symlink(), "Missing original v1.2 config")
    data = original.read_bytes()
    expected = json.loads(RECORD.read_text())["sha256"]["v12.config"]
    check(sha256(data).hexdigest() == expected, "Published v1.2 kernel config hash mismatch")
    live["validate"](data.decode(), live=False)
    check((WORK / "linux-7.4.tar.xz").is_file() and SRC.is_dir(), "Missing cached v1 source")
    v1["source"]()
    obj = WORK / "install-yoga-kernel"
    obj.mkdir(exist_ok=True)
    config = obj / ".config"
    check(not obj.is_symlink() and not config.is_symlink(), "Unexpected kernel build paths")
    config.write_bytes(data)
    run("bash", SRC / "scripts/config", "--file", config,
        *(word for key in BUILTINS for word in ("--enable", key)),
        *(word for key in DISABLED for word in ("--disable", key)),
        "--set-str", "CMDLINE", INSTALL_CMD)
    jobs = min(8, os.cpu_count() or 2)
    make = ["make", "-s", "-C", SRC, f"O={obj}", "ARCH=arm64", f"-j{jobs}"]
    run(*make, "olddefconfig")
    resolved = config.read_bytes()
    validate(resolved.decode())
    run(*make, "Image")
    final = config.read_bytes()
    validate(final.decode())
    check(final == resolved, "Kernel config changed during compilation")
    kernel = (obj / "arch/arm64/boot/Image").read_bytes()
    runpy.run_path(str(TOOLS / "verify-iso"))["check_linux"](kernel)
    check((INSTALL_CMD + "\0").encode("utf-16le") in kernel, "Missing installer EFI command line")
    with saved.open("xb") as stream:
        stream.write(final)
    with image.open("xb") as stream:
        stream.write(kernel)
    return image
