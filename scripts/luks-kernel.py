"""Build distinct Yoga and ARM64 rehearsal kernels for a userspace-unlocked LUKS2 root."""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy


HERE = Path(__file__).resolve().parent
full = runpy.run_path(str(HERE / "full-kernel.py"))
v1 = full["v1"]
WORK, OUT, SRC, check, run = (v1[k] for k in ("WORK", "OUT", "SRC", "require", "run"))
RESULTS = HERE.parent / "docs/results"
embedded_config = full["wifi"]["embedded_config"]
vm_config = full["parts"]["install"]["vm_config"]
CMD = full["CMD"]

# MD is the menu containing device mapper. RAID (BLK_DEV_MD) remains disabled.
# cryptsetup handles LUKS2 in userspace and passes aes-xts-plain64 to dm-crypt.
# plain64 is an IV mode in that target, not a separate kernel option.
OPTIONS = {
    "drivers/md/Kconfig": ("MD", "BLK_DEV_DM", "DM_CRYPT"),
    "drivers/block/Kconfig": ("BLK_DEV_LOOP", "BLK_DEV_LOOP_MIN_COUNT"),
    "crypto/Kconfig": ("CRYPTO_AES", "CRYPTO_XTS", "CRYPTO_SHA256"),
}
ENABLE = ("MD", "BLK_DEV_DM", "DM_CRYPT", "BLK_DEV_LOOP", "CRYPTO", "CRYPTO_AES",
          "CRYPTO_XTS", "CRYPTO_SHA256", "KEYS", "DEVTMPFS", "DEVTMPFS_MOUNT", "IKCONFIG")
SELECTED = ("CRYPTO_SKCIPHER", "CRYPTO_ECB", "CRYPTO_MANAGER", "CRYPTO_LIB_AES", "CRYPTO_LIB_SHA256")
DISABLE = ("BLK_DEV_MD", "DM_INIT", "CRYPTO_USER_API_HASH", "CRYPTO_USER_API_SKCIPHER",
           "CRYPTO_USER_API_AEAD", "CRYPTO_USER_API_RNG")


def validate(config_text, virtual=False):
    """Apply the existing profile with only the MD menu and on-demand loop exceptions."""
    values = v1["settings"](config_text)
    lines = config_text.splitlines()
    check(len(values) == sum(s.startswith("CONFIG_") for s in lines), "Duplicate kernel setting")
    check("m" not in values.values(), "Loadable modules are forbidden")
    for key in ENABLE + SELECTED:
        check(values.get("CONFIG_" + key) == "y", f"Missing LUKS built-in {key}")
    check(values.get("CONFIG_BLK_DEV_LOOP_MIN_COUNT") == "0", "Expected zero initial loop devices")
    for key in DISABLE:
        check(values.get("CONFIG_" + key, "n") == "n", f"Unexpected LUKS kernel setting {key}")
    for key, value in values.items():
        if key.startswith(("CONFIG_MD_", "CONFIG_DM_")) and key != "CONFIG_DM_CRYPT":
            check(value == "n", f"Unexpected RAID or device-mapper option {key}")
    prior = "\n".join(s for s in lines if s not in {"CONFIG_MD=y", "CONFIG_BLK_DEV_LOOP=y"}) + "\n"
    (vm_config if virtual else full["validate"])(prior)


def check_image(kernel, config, virtual=False):
    if virtual:
        check(kernel[56:60] == b"ARM\x64", "Expected ARM64 virtual Image")
        check(embedded_config(kernel) == config, "Virtual Image and kernel config disagree")
    else:
        full["check_image"](kernel, config)


def regular(path):
    check(path.is_file() and not path.is_symlink(), f"Missing or unsafe input {path.name}")
    return path.read_bytes()


def baselines():
    """Read the signed-off build hashes and recover the exact archived configs."""
    record = json.loads((RESULTS / "v17-build.json").read_bytes())
    source = OUT / "full-xrjwebtd"
    image = regular(source / "Image")
    check(sha256(image).hexdigest() == record["sha256"]["Image"], "v1.7 Image hash mismatch")
    config_path = source / "full.config"
    config = regular(config_path) if os.path.lexists(config_path) else embedded_config(image)
    check(sha256(config).hexdigest() == record["sha256"]["full.config"], "v1.7 config hash mismatch")
    full["validate"](config.decode())
    check_image(image, config)
    vm = regular(OUT / "installer-x77256zj/virtual-Image")
    v13 = json.loads((RESULTS / "v13-build.json").read_bytes())
    check(sha256(vm).hexdigest() == v13["rehearsal"]["sha256"]["SGL.EFI"]
          == record["rehearsal"]["sha256"]["SGL.EFI"], "Virtual Image hash mismatch")
    # Prefer the config bound to the pinned Image, even if a later VM build
    # has reused the old object directory.
    if b"IKCFG_ST" in vm:
        virtual = embedded_config(vm)
    else:
        virtual = regular(WORK / "install-vm-kernel/.config")
    vm_config(virtual.decode())
    return config, virtual


def compile_image(data, virtual):
    obj = WORK / ("luks-vm-kernel" if virtual else "luks-yoga-kernel")
    obj.mkdir(exist_ok=True)
    config = obj / ".config"
    check(not obj.is_symlink() and not config.is_symlink() and
          (not config.exists() or (config.is_file() and config.stat().st_nlink == 1)),
          "Unexpected LUKS kernel build paths")
    config.write_bytes(data)
    run("bash", SRC / "scripts/config", "--file", config,
        *(word for key in ENABLE for word in ("--enable", key)),
        *(word for key in DISABLE for word in ("--disable", key)),
        "--set-val", "BLK_DEV_LOOP_MIN_COUNT", "0")
    jobs = min(8, os.cpu_count() or 2)
    make = ["make", "-s", "-C", SRC, f"O={obj}", "ARCH=arm64", f"-j{jobs}"]
    run(*make, "olddefconfig")
    resolved = config.read_bytes()
    validate(resolved.decode(), virtual)
    run(*make, "Image")
    check(config.read_bytes() == resolved, "Kernel config changed during compilation")
    kernel = regular(obj / "arch/arm64/boot/Image")
    check_image(kernel, resolved, virtual)
    return kernel, resolved


def build(stage: Path) -> tuple[Path, Path]:
    stage = Path(stage)
    check(stage.is_dir() and not stage.is_symlink(), "Expected a private staging directory")
    outputs = [stage / name for name in ("Image", "luks.config", "virtual-Image", "luks-vm.config")]
    check(not any(os.path.lexists(p) for p in outputs), "LUKS kernel output already exists")
    hardware, virtual = baselines()
    check((WORK / "linux-7.4.tar.xz").is_file() and SRC.is_dir(), "Missing cached v1 source")
    v1["source"]()
    # Confirm the symbols in this cached Linux 7.4 tree before a long rebuild.
    for path, keys in OPTIONS.items():
        definitions = set(re.findall(r"^\s*(?:menu)?config\s+(\w+)", (SRC / path).read_text(), re.M))
        check(set(keys) <= definitions, f"Missing Linux 7.4 options in {path}: {sorted(set(keys)-definitions)}")
    yoga = compile_image(hardware, False)
    guest = compile_image(virtual, True)
    for path, data in zip(outputs, (*yoga, *guest)):
        with path.open("xb") as stream:
            stream.write(data)
    return outputs[0], outputs[2]
