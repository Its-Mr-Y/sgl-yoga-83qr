#!/usr/bin/env python3
"""Layer battery & deep-idle PM options in kernel/battery-pm.txt onto a hardware kernel config.

pm-kernel.py CONFIG yoga|vm [--enable-power-gating] [--stage 1|2|3|4]
CONFIG is a hardware kernel config (hw.config from hw-kernel.py, or /proc/config.gz unpacked
on the Yoga). Nothing is installed. Results go under $SGL_WORK_DIR/pm-yoga and pm-vm.
"""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
hw = runpy.run_path(str(HERE / "hw-kernel.py"))
v1 = hw["v1"]
WORK, SRC, check, run = (hw[k] for k in ("WORK", "SRC", "check", "run"))

PM_ADD = tuple(
    line.split("#", 1)[0].strip()
    for line in (HERE.parent / "kernel/battery-pm.txt").read_text().splitlines()
    if line.split("#", 1)[0].strip()
)
# Disable hardware-excluded options plus ACPI, hibernation, and default ASPM (superseded by
# PCIEASPM_POWER_SUPERSAVE).
PM_OFF = hw["OFF"] + ("ACPI", "HIBERNATION", "PCIEASPM_DEFAULT")
# Kconfig choice entries that battery-pm.txt may intentionally supersede.
CHOICE_REPLACED = (
    "CONFIG_PCIEASPM_DEFAULT",
    "CONFIG_PCIEASPM_POWERSAVE",
    "CONFIG_PCIEASPM_PERFORMANCE",
    "CONFIG_HZ_PERIODIC",
    "CONFIG_NO_HZ_FULL",
    "CONFIG_CPU_FREQ_DEFAULT_GOV_PERFORMANCE",
    "CONFIG_CPU_FREQ_DEFAULT_GOV_POWERSAVE",
    "CONFIG_CPU_FREQ_DEFAULT_GOV_USERSPACE",
    "CONFIG_CPU_FREQ_DEFAULT_GOV_ONDEMAND",
    "CONFIG_CPU_FREQ_DEFAULT_GOV_CONSERVATIVE",
)
IGNORE_FLAGS = ("clk_ignore_unused", "pd_ignore_unused", "regulator_ignore_unused")
PM_CMDLINE_ARGS = (
    "pcie_aspm.policy=powersupersave",
    "nvme_core.default_ps_max_latency_us=5500",
)
STAGE_REMOVALS = {
    1: (),
    2: ("regulator_ignore_unused",),
    3: ("regulator_ignore_unused", "pd_ignore_unused"),
    4: IGNORE_FLAGS,
}


def resolve_stage(power_gating=False, stage=None):
    """Resolve the staged *_ignore_unused removal level (1..4)."""
    if stage is None:
        return 4 if power_gating else 1
    check(stage in STAGE_REMOVALS, f"Invalid power-gating stage {stage!r}; expected 1..4")
    check(not (power_gating and stage != 4), "--enable-power-gating conflicts with --stage != 4")
    return stage


def build_cmdline(old_cmdline, stage=1):
    """Inject ASPM/APST args and strip the stage's *_ignore_unused boot flags."""
    removed = set(STAGE_REMOVALS[stage])
    pm_prefixes = ("pcie_aspm.policy=", "nvme_core.default_ps_max_latency_us=")
    tokens = [
        tok for tok in old_cmdline.strip('"').split()
        if tok not in removed and not tok.startswith(pm_prefixes)
    ]
    # Insert right before efi= to match kernel/battery-cmdline.txt, or append otherwise.
    insert_at = next((i for i, tok in enumerate(tokens) if tok.startswith("efi=")), len(tokens))
    tokens[insert_at:insert_at] = list(PM_CMDLINE_ARGS)
    return " ".join(tokens)


def validate_base(base, virtual=False):
    """Verify the input config already satisfies hardware kernel requirements."""
    old = v1["settings"](base)
    check(len(old) == sum(s.startswith("CONFIG_") for s in base.splitlines()),
          "Duplicate setting in base config")
    check("m" not in old.values(), "Base config contains loadable modules")
    for key in hw["ADD"] + hw["SELECTED"]:
        check(old.get("CONFIG_" + key) == "y", f"Base config missing hardware built-in {key}")
    for key in hw["OFF"]:
        check(old.get("CONFIG_" + key, "n") == "n", f"Base config enables forbidden option {key}")
    if not virtual:
        check(old.get("CONFIG_CMDLINE_FORCE") == "y",
              "Base config must enable CONFIG_CMDLINE_FORCE")
        check(bool(old.get("CONFIG_CMDLINE", '""').strip('"').strip()),
              "Base config has an empty CONFIG_CMDLINE")
        check(not any(old.get("CONFIG_" + k) == "y" for k in ("VIRTIO_BLK", "USB_PCI")),
              "Virtual driver in Yoga base config")


def _validate_cmdline(old, new, stage):
    """Enforce forced command line, PM args, staged *_ignore_unused removal, and boot safety."""
    check(new.get("CONFIG_CMDLINE_FORCE") == "y", "CONFIG_CMDLINE_FORCE must remain enabled")
    check("CONFIG_CMDLINE" in old and "CONFIG_CMDLINE" in new, "Missing CONFIG_CMDLINE")
    old_raw = old["CONFIG_CMDLINE"].strip('"')
    check(bool(old_raw.strip()), "Base config has an empty CONFIG_CMDLINE")
    expected = f'"{build_cmdline(old_raw, stage)}"'
    check(new["CONFIG_CMDLINE"] == expected,
          f"Unexpected command line: {new['CONFIG_CMDLINE']} != {expected}")

    old_tokens = old_raw.split()
    new_tokens = new["CONFIG_CMDLINE"].strip('"').split()
    for arg in PM_CMDLINE_ARGS:
        check(arg in new_tokens, f"Missing PM command-line argument {arg}")
    removed = set(STAGE_REMOVALS[stage])
    for flag in IGNORE_FLAGS:
        if flag in removed:
            check(flag not in new_tokens, f"Power-gating flag not stripped: {flag}")
        elif flag in old_tokens:
            check(flag in new_tokens, f"Staged flag unexpectedly removed: {flag}")
    check("acpi=on" not in new_tokens and "acpi=force" not in new_tokens,
          "ACPI must remain disabled")
    for critical in ("acpi=off", "dtb=/YOGA.DTB", "initrd=/INITRD.GZ", "rdinit=/init"):
        if critical in old_tokens:
            check(critical in new_tokens, f"Critical boot argument removed: {critical}")


def _hw_baseline(base, new_cfg, virtual):
    """Normalize intentional choice and cmdline transitions before delegating to hw.validate()."""
    lines = []
    for line in base.splitlines():
        if line.startswith("CONFIG_"):
            key = line.split("=", 1)[0]
            if key in CHOICE_REPLACED and new_cfg.get(key) != "y":
                continue
            if not virtual and key == "CONFIG_CMDLINE" and "CONFIG_CMDLINE" in new_cfg:
                lines.append(f"CONFIG_CMDLINE={new_cfg['CONFIG_CMDLINE']}")
                continue
        lines.append(line)
    return "\n".join(lines) + ("\n" if base.endswith("\n") else "")


def validate(text, base, virtual=False, power_gating=False, stage=None):
    """Validate PM Kconfig additions, command-line policy, and all hardware invariants."""
    active_stage = resolve_stage(power_gating, stage)
    old, new = v1["settings"](base), v1["settings"](text)
    check(len(new) == sum(s.startswith("CONFIG_") for s in text.splitlines()),
          "Duplicate kernel setting")
    check("m" not in new.values(), "Loadable modules are forbidden")
    for key in PM_ADD:
        check(new.get("CONFIG_" + key) == "y", f"Missing PM built-in {key}")
    for key in PM_OFF:
        check(new.get("CONFIG_" + key, "n") == "n", f"Unexpected disabled option {key}")
    if virtual:
        check(new.get("CONFIG_CMDLINE_FORCE", "n") == "n",
              "Virtual kernel must not force CONFIG_CMDLINE")
        check(new.get("CONFIG_CMDLINE", '""') == '""',
              "Virtual kernel must have empty CONFIG_CMDLINE")
    else:
        _validate_cmdline(old, new, active_stage)
    hw["validate"](text, _hw_baseline(base, new, virtual), virtual)


def build(source, virtual=False, power_gating=False, stage=None):
    """Layer kernel/battery-pm.txt onto a hardware kernel config and compile Image."""
    active_stage = resolve_stage(power_gating, stage)
    source = Path(source)
    check(source.is_file() and not source.is_symlink(), f"Missing or unsafe config {source}")
    base = source.read_text()
    validate_base(base, virtual)

    v1["source"]()
    hw["patch_source"]()
    obj = WORK / ("pm-vm" if virtual else "pm-yoga")
    obj.mkdir(parents=True, exist_ok=True)
    config = obj / ".config"
    check(not obj.is_symlink() and not config.is_symlink(), "Unexpected PM kernel build paths")
    config.write_text(base)

    words = [w for k in PM_ADD + (hw["VM"] if virtual else ()) for w in ("--enable", k)]
    words += [w for k in PM_OFF for w in ("--disable", k)]
    if virtual:
        words += ["--disable", "CMDLINE_FORCE", "--set-str", "CMDLINE", ""]
    else:
        cmdline = build_cmdline(v1["settings"](base)["CONFIG_CMDLINE"], active_stage)
        words += ["--enable", "CMDLINE_FORCE", "--set-str", "CMDLINE", cmdline]

    run("bash", SRC / "scripts/config", "--file", config, *words)
    jobs = int(os.environ.get("SGL_JOBS", os.cpu_count() or 2))
    make = ["make", "-s", "-C", SRC, f"O={obj}", "ARCH=arm64", f"-j{jobs}"]
    run(*make, "olddefconfig")
    text = config.read_text()
    validate(text, base, virtual, stage=active_stage)
    run(*make, "Image")
    check(config.read_text() == text, "Kernel config changed during compilation")
    image = obj / "arch/arm64/boot/Image"
    if not virtual:
        command = v1["settings"](text)["CONFIG_CMDLINE"].strip('"')
        check((command + "\0").encode("utf-16le") in image.read_bytes(), "Wrong EFI command line")
    print("PASS", image, sha256(image.read_bytes()).hexdigest(), flush=True)
    return image


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("config", type=Path, help="Hardware kernel .config (or unpacked /proc/config.gz)")
    parser.add_argument("target", choices=("yoga", "vm"), help="Target build profile")
    parser.add_argument("--enable-power-gating", action="store_true",
                        help="Strip clk_ignore_unused, pd_ignore_unused, and regulator_ignore_unused (Stage 4)")
    parser.add_argument("--stage", type=int, choices=tuple(STAGE_REMOVALS),
                        help="Staged *_ignore_unused removal level (1..4)")
    args = parser.parse_args(argv)
    build(args.config, virtual=(args.target == "vm"),
          power_gating=args.enable_power_gating, stage=args.stage)


if __name__ == "__main__":
    main()
