"""Build a separate ARM64 kernel for the RAM-only Yoga WCN7850 trial."""
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy


TOOLS = Path(__file__).resolve().parent
install = runpy.run_path(str(TOOLS / "install-kernel.py"))
live, v1 = install["live"], install["v1"]
check, run = v1["require"], v1["run"]
WORK, OUT, SRC = (v1[k] for k in ("WORK", "OUT", "SRC"))
RECORD = TOOLS.parent / "docs/results/v13-build.json"
CMD = install["INSTALL_CMD"]

# The trial DTB enables PCIe4 only. Keep PCIe host support, but remove the
# storage driver too so even a board with an unexpected SSD cannot bind it.
EXCEPTIONS = ("PCI", "PCIE_QCOM")
NVME = ("BLK_DEV_NVME", "NVME_CORE")
RETAIN = tuple(k for k in install["BUILTINS"] + install["SELECTED"] if k not in NVME)
# Linux 7.4 builds the PCI transport into ATH12K. Kconfig selects MHI, QMI
# and QRTR. Check those selections after olddefconfig, before compiling.
WIFI = (
    "NET", "NETDEVICES", "PACKET", "UNIX", "INET", "IPV6", "WIRELESS",
    "WLAN", "WLAN_VENDOR_ATH", "RFKILL", "CFG80211", "MAC80211", "ATH12K",
    "CFG80211_REQUIRE_SIGNED_REGDB", "CFG80211_USE_KERNEL_REGDB_KEYS",
    "POWER_SEQUENCING", "POWER_SEQUENCING_QCOM_WCN", "QCOM_SCM",
    "FW_LOADER", "FW_LOADER_USER_HELPER", "IKCONFIG", "IKCONFIG_PROC",
)
SELECTED = ("QCOM_QMI_HELPERS", "MHI_BUS", "QRTR", "QRTR_MHI", "FW_LOADER_SYSFS")
DISABLED = install["DISABLED"] + NVME + (
    "MODULES", "ATH12K_AHB", "MHI_BUS_EP", "FW_LOADER_USER_HELPER_FALLBACK",
)


def validate(text):
    """Allow only the two PCI exceptions to the original RAM-boot policy."""
    values = v1["settings"](text)
    lines = text.splitlines()
    check(len(values) == sum(s.startswith("CONFIG_") for s in lines),
          "Duplicate kernel configuration setting")
    check(values.get("CONFIG_CMDLINE") == f'"{CMD}"', "Unexpected Wi-Fi command line")
    check("m" not in values.values(), "Loadable modules are forbidden")
    check(values.get("CONFIG_EXTRA_FIRMWARE") == '""', "Unexpected embedded firmware")
    for key in RETAIN + WIFI + SELECTED:
        check(values.get("CONFIG_" + key) == "y", f"Missing Wi-Fi trial built-in {key}")
    for key in DISABLED:
        check(values.get("CONFIG_" + key, "n") == "n", f"Unexpected Wi-Fi trial driver {key}")
    allowed = {f"CONFIG_{key}=y" for key in EXCEPTIONS}
    original = "\n".join(s for s in lines if s not in allowed)
    live["validate"](original.replace(CMD, live["V12_CMD"]), live=False)


def embedded_config(kernel):
    """Read the kernel's own IKCONFIG payload from an uncompressed ARM64 Image."""
    start = kernel.index(b"IKCFG_ST") + 8
    return gzip.decompress(kernel[start:kernel.index(b"IKCFG_ED", start)])


def baseline():
    """Recover the published v1.3 config even if only its EFI kernel remains."""
    hashes = json.loads(RECORD.read_text())["sha256"]
    cache = OUT / "installer-x77256zj"
    config = cache / "install.config"
    if os.path.lexists(config):
        check(config.is_file() and not config.is_symlink(), "Invalid v1.3 config path")
        data = config.read_bytes()
    else:
        images = (cache / "Image", TOOLS.parent / "work/candidate/internal-boot/SGL.EFI")
        image = next((p for p in images if p.is_file() and not p.is_symlink()), None)
        check(image is not None, "Missing cached v1.3 install.config or original Image")
        kernel = image.read_bytes()
        check(sha256(kernel).hexdigest() == hashes["Image"], "Published v1.3 Image hash mismatch")
        data = embedded_config(kernel)
    check(sha256(data).hexdigest() == hashes["install.config"], "Published v1.3 config hash mismatch")
    install["validate"](data.decode())
    return data


def build(stage):
    """Build from cached Linux 7.4 and stage only the checked Image and config."""
    stage = Path(stage)
    check(stage.is_dir() and not stage.is_symlink(), "Expected a private staging directory")
    image, saved = stage / "Image", stage / "wifi.config"
    check(not any(os.path.lexists(p) for p in (image, saved)), "Wi-Fi kernel output already exists")
    data = baseline()
    check((WORK / "linux-7.4.tar.xz").is_file() and SRC.is_dir(), "Missing cached v1 source")
    v1["source"]()
    obj = WORK / "wifi-yoga-kernel"
    obj.mkdir(exist_ok=True)
    config = obj / ".config"
    check(not obj.is_symlink() and not config.is_symlink(), "Unexpected kernel build paths")
    config.write_bytes(data)
    run("bash", SRC / "scripts/config", "--file", config,
        *(word for key in WIFI for word in ("--enable", key)),
        *(word for key in DISABLED for word in ("--disable", key)))
    jobs = min(8, os.cpu_count() or 2)
    make = ["make", "-s", "-C", SRC, f"O={obj}", "ARCH=arm64", f"-j{jobs}"]
    run(*make, "olddefconfig")
    resolved = config.read_bytes()
    validate(resolved.decode())
    run(*make, "Image")
    check(config.read_bytes() == resolved, "Kernel config changed during compilation")
    kernel = (obj / "arch/arm64/boot/Image").read_bytes()
    runpy.run_path(str(TOOLS / "verify-iso"))["check_linux"](kernel)
    check((CMD + "\0").encode("utf-16le") in kernel, "Missing Wi-Fi EFI command line")
    check(embedded_config(kernel) == resolved, "Wi-Fi Image has a stale kernel config")
    with saved.open("xb") as stream:
        stream.write(resolved)
    with image.open("xb") as stream:
        stream.write(kernel)
    return image
