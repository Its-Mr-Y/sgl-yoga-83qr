# Battery Life & Deep-Idle Power Management for Yoga 83QR

**Static, DT-overlay, and mock-sysfs tests pass in the build environment. Physical Yoga Slim 7x Gen 11 (83QR / X2E-80-100 Mahua) kernel compilation, boot, and wattage/residency measurements are not yet run.**

This branch (`feat/battery-deep-idle-pm`) adds four coordinated layers to enable clock, power-domain, and regulator power gating, deep CPU/cluster/SoC idle states, PCIe ASPM L1 substates, NVMe APST, USB runtime suspend, QCOM RPMH sleep-state telemetry, and an automatic userspace power-profile manager without modifying the pinned upstream board source ([hardware/glymur-lenovo-yoga-slim7x.dts](../hardware/glymur-lenovo-yoga-slim7x.dts)).

## Components Added

| Component | Path | Purpose |
| --- | --- | --- |
| PM Kconfig fragment | [kernel/battery-pm.txt](../kernel/battery-pm.txt) | 17 built-in (`=y`) ARM64/Qualcomm PM, PSCI cpuidle, CPUFreq/EAS, ASPM `powersupersave`, and `QCOM_STATS` symbols |
| PM kernel builder | [scripts/pm-kernel.py](../scripts/pm-kernel.py) | Layers `battery-pm.txt` onto a verified `hw.config`, enforces staged `*_ignore_unused` removal, and validates `hw-kernel.py` invariants |
| Staged cmdline plan | [kernel/battery-cmdline.txt](../kernel/battery-cmdline.txt) | Stage 1–4 `CONFIG_CMDLINE` strings and per-stage hardware verification gates |
| Full PM DT overlay | [hardware/overlays/yoga-83qr-battery-pm.dtso](../hardware/overlays/yoga-83qr-battery-pm.dtso) | Disables unpopulated WWAN, enables USB2 HS resume terminations, and allows LPM/HPM load scaling on 11 verified PHY/repeater LDOs |
| Minimal WWAN overlay | [hardware/overlays/yoga-83qr-disable-wwan.dtso](../hardware/overlays/yoga-83qr-disable-wwan.dtso) | Isolates only the unpopulated WWAN slot (`&pcie6`, `&pcie6_phy`, `&vreg_wwan`) |
| Power manager & service | [host/power/sgl-power](../host/power/sgl-power), [sgl-power.service](../host/power/sgl-power.service), [90-sgl-power.rules](../host/power/90-sgl-power.rules) | POSIX `/bin/sh` profile manager (`ultra-battery`, `balanced`, `performance`, `auto`, `status`, `daemon`) with systemd and udev AC/battery integration |
| Automated unit/DT tests | [tests/test_battery_pm.py](../tests/test_battery_pm.py) | Validates `pm-kernel.py`, `battery-pm.txt`, `battery-cmdline.txt`, `sgl-power` syntax & mock-sysfs behavior, and `cpp-13`+`dtc`+`fdtoverlay`+`audit-v12` overlay safety |

## Expected Power-Saving Mechanisms

1. **Staged removal of `*_ignore_unused` boot flags ([kernel/battery-cmdline.txt](../kernel/battery-cmdline.txt), [scripts/pm-kernel.py](../scripts/pm-kernel.py)):**
   - The v1 bringup kernel ([kernel/yoga83qr.cfg](../kernel/yoga83qr.cfg)) booted with `clk_ignore_unused pd_ignore_unused regulator_ignore_unused` because display ran on `DRM_EFIDRM`/`DRM_SIMPLEDRM` without native `DRM_MSM`, `CLK_GLYMUR_DISPCC`, `PHY_QCOM_EDP`, PCIe, NVMe, or remoteproc consumers. Dropping those flags in v1 would have allowed `clk_disable_unused`, `genpd_power_off_unused`, and `regulator_init_complete` to cut UEFI-initialized display clocks, MDSS/MMCX/MXC domains, and eDP rails.
   - Because [kernel/hardware.txt](../kernel/hardware.txt) and `kernel/patches/0001-*.patch`–`0002-*.patch` now bind native Linux consumers, `pm-kernel.py` removes the flags in four reversible stages while preserving `acpi=off`, `dtb=/YOGA.DTB`, `initrd=/INITRD.GZ`, and `rdinit=/init`:
     - **Stage 1 (`--stage 1`, default):** retains all three `*_ignore_unused` flags; adds `pcie_aspm.policy=powersupersave` and `nvme_core.default_ps_max_latency_us=5500`.
     - **Stage 2 (`--stage 2`):** strips `regulator_ignore_unused` so `regulator_init_complete` powers off unconsumed rails.
     - **Stage 3 (`--stage 3`):** strips `regulator_ignore_unused` and `pd_ignore_unused` so `genpd_power_off_unused` gates idle GDSCs and `rpmhpd` power domains.
     - **Stage 4 (`--stage 4` or `--enable-power-gating`):** strips `clk_ignore_unused` as well for full clock, power-domain, and regulator gating. (`STAGE4_QUIET_CMDLINE` in `kernel/battery-cmdline.txt` documents optionally dropping `earlycon=efifb keep_bootcon` after verifying the LUKS prompt.)
2. **PSCI deep CPU/cluster/system idle & Energy-Aware Scheduling ([kernel/battery-pm.txt](../kernel/battery-pm.txt)):**
   - Pins `NO_HZ_IDLE`, `CPU_IDLE`, `ARM_PSCI_CPUIDLE`, and `ARM_PSCI_CPUIDLE_DOMAIN`, binding `/cpus/idle-states` (`cpu_c4`, retention `0x00000004`, min residency 1000 us) and hierarchical `/cpus/domain-idle-states` (`cluster_cl5` `0x01000054`, `domain_ss3` `0x0200c354`) in `glymur.dtsi`.
   - Pins `CPU_FREQ`, `CPU_FREQ_GOV_SCHEDUTIL`, `CPU_FREQ_GOV_POWERSAVE`, `CPU_FREQ_DEFAULT_GOV_SCHEDUTIL`, and `ENERGY_MODEL` for the asymmetric 2×6 Mahua topology (`cpu0`–`cpu5` `capacity-dmips-mhz = <1024>`, `cpu6`–`cpu11` `capacity-dmips-mhz = <1372>` via `&scmi_perf`), plus `WQ_POWER_EFFICIENT_DEFAULT`, `PM`, `SUSPEND`, and `PM_SLEEP`.
   - Disables `ACPI`, `HIBERNATION`, and `PCIEASPM_DEFAULT` (superseded by `PCIEASPM_POWER_SUPERSAVE`).
3. **PCIe ASPM L1SS & NVMe APST:**
   - Enables `CONFIG_PCIEASPM=y` and `CONFIG_PCIEASPM_POWER_SUPERSAVE=y` along with `pcie_aspm.policy=powersupersave` so `pcie4` (WCN7850) and `pcie5` (NVMe) can enter L0s/L1 and L1.1/L1.2 substates when supported by the endpoint and root port.
   - Sets `nvme_core.default_ps_max_latency_us=5500` on boot (`25000` us in `sgl-power ultra-battery`, `0` us in `performance`) to allow NVMe Autonomous Power State Transitions during idle.
4. **QCOM RPMH & SMEM sleep-state residency (`CONFIG_QCOM_STATS=y`):**
   - `scripts/build-v1` converts all `=m` symbols in `defconfig` to disabled because `CONFIG_MODULES` is off. Building `DEBUG_FS=y` and `QCOM_STATS=y` directly binds `sram@c30f000` (`"qcom,rpmh-stats"`) and exposes `/sys/kernel/debug/qcom_stats/{cxsd,aosd,ddr}` (accumulated sleep counts and 19.2 MHz durations for CX collapse `CXSD`, AOSS sleep `AOSD`, and DDR sleep).
5. **DT overlays ([hardware/overlays/](../hardware/overlays/)):**
   - Both overlays disable `&pcie6` (`/soc@0/pcie@1c00000`), `&pcie6_phy` (`/soc@0/phy@1c06000`), and `&vreg_wwan` (`/regulator-wwan`) for the unpopulated WWAN M.2 slot (which drives TLMM 149/150/151/246).
   - `yoga-83qr-battery-pm.dtso` also adds `snps,resume-hs-terminations` to `&usb_0`, `&usb_1`, and `&usb_2` (matching post-v7.4 upstream `glymur.dtsi` for runtime/system USB2 HS suspend), and adds `regulator-allow-set-load` with `RPMH_REGULATOR_MODE_LPM` (`1`) / `RPMH_REGULATOR_MODE_HPM` (`3`) on 11 PHY/eUSB2 repeater LDOs (`vreg_l7b_e0`, `vreg_l1c_e1`, `vreg_l4c_e1`, `vreg_l2f_e0`, `vreg_l3f_e0`, `vreg_l1f_e1`, `vreg_l2f_e1`, `vreg_l4f_e1`, `vreg_l1h_e0`, `vreg_l2h_e0`, `vreg_l4h_e0`) without altering voltage bounds or initial boot modes.
   - Hardware safety invariants preserved: `hardware/glymur-lenovo-yoga-slim7x.dts` SHA-256 unchanged, 2×6 12-CPU Mahua topology without cluster-2 PMICs, TLMM GPIO 65 EC reset reservation `<4 4>, <10 2>, <44 4>, <65 1>` intact, and all critical thermal trips `<= 115000` mC.
6. **Userspace profile manager ([host/power/README.md](../host/power/README.md)):**
   - Coordinates CPUFreq governors/caps, `cpuidle` state enablement, PCIe ASPM & device runtime PM, NVMe APST latency & runtime PM, `iw` Wi-Fi power save, USB autosuspend (keeping HID `bInterfaceClass == 03` devices `on`), OLED backlight caps (45% `ultra-battery` / 80% `balanced`, only lowering brightness), VM writeback/laptop mode, and `workqueue.power_efficient`.

*Note on savings estimates:* Exact watt reductions, `CXSD`/`AOSD` residency percentages, and battery runtime gains are **not** estimated or claimed here because no physical Yoga 83QR power measurements have been collected yet on this branch.

## Verification Status

| Check | Status | Notes |
| --- | --- | --- |
| `scripts/pm-kernel.py` stage logic, cmdline generation, Kconfig policy, simulated `build()` | Pass | Verified in [tests/test_battery_pm.py](../tests/test_battery_pm.py) |
| `kernel/battery-pm.txt` & `kernel/battery-cmdline.txt` contract | Pass | Verified against `pm-kernel.py` and `hw-kernel.py` invariants |
| `host/power/sgl-power` shell syntax (`sh -n`, `bash -n`, `dash -n`) & mock-sysfs/procfs/debugfs tests | Pass | Covers `ultra-battery`, `balanced`, `performance`, `auto`, `--if-changed`, OLED cap floor, HID exclusion, and `status` output |
| `cpp-13` + `dtc` + `fdtoverlay` + `scripts/audit-v12.py` on both `.dtso` overlays against v7.4 Mahua base DTB | Pass | Verified 12 CPUs, GPIO 65 EC reset reservation, no cluster-2 PMICs, thermal trips `<= 115000` mC, regulator voltage sanity, and target overlay properties |
| Physical Yoga 83QR kernel build, cold boot, LUKS unlock, `s2idle`, and power/residency measurement | **Not yet run** | Requires physical hardware test per procedure below |

## Physical Measurement & Staged Validation Procedure

Before testing on the Yoga 83QR, keep recovery media (`images/sgl-83qr-recovery`) on a spare USB stick and back up the working `SGL.EFI`, `YOGA.DTB`, and `INITRD.GZ` from the EFI system partition. Because `CONFIG_CMDLINE_FORCE=y` is enabled, each stage change requires rebuilding `SGL.EFI` (the kernel `Image`).

### 1. Build Kernel Stages & Merged DTB

From a verified `hw.config` (for example `/proc/config.gz` unpacked from the working [hardware kernel](HARDWARE-KERNEL.md)):

```sh
# Build Stage 1 first (retains all *_ignore_unused flags)
python3 -B scripts/pm-kernel.py hw.config yoga --stage 1

# Build merged Mahua DTB with the PM overlay (or yoga-83qr-disable-wwan.dtso first)
# cpp-13 + dtc compile hardware/overlays/yoga-83qr-battery-pm.dtso -> battery-pm.dtbo
# fdtoverlay -i mahua-lenovo-yoga-slim7x.dtb -o YOGA.DTB battery-pm.dtbo
# python3 -B scripts/audit-v12.py ...   # verify YOGA.DTB invariants before copying to ESP
```

Install [host/power/](../host/power/README.md) on the Yoga rootfs (`sgl-power`, `sgl-power.service`, `90-sgl-power.rules`), then mount `debugfs` if not already mounted (`mount -t debugfs none /sys/kernel/debug`).

### 2. Baseline Measurement (Stage 0, Before PM Changes)

Perform on battery (unplugged from USB-PD), after booting to Xfce and waiting 2 minutes for startup activity to settle:

1. Record display brightness (`/sys/class/backlight/*/brightness`), Wi-Fi association state, and running services.
2. Sample battery draw over a 5-minute completely idle window (no user input, fixed display brightness, `date` + `power_now` or `voltage_now`/`current_now` every 10–30 s):
   ```sh
   cat /sys/class/power_supply/qcom-battmgr-bat/status
   cat /sys/class/power_supply/qcom-battmgr-bat/power_now
   cat /sys/class/power_supply/qcom-battmgr-bat/voltage_now /sys/class/power_supply/qcom-battmgr-bat/current_now
   ```
3. Record baseline thermal temperatures (`/sys/class/thermal/thermal_zone*/temp`) and any PCIe/NVMe/USB runtime PM state.

### 3. Staged Progression (Stages 1 → 2 → 3 → 4)

Advance **one stage per verified boot** (`--stage 1`, `--stage 2`, `--stage 3`, `--stage 4`):

1. **Boot & peripheral sanity:** Confirm LUKS2 passphrase prompt visibility, Xfce desktop (`msmdrmfb`), `dp_aux_backlight`, NVMe root, WCN7850 Wi-Fi (`ath12k`), Bluetooth, and USB-C/USB ports. Check `dmesg` for regulator, genpd, clock, or PCIe AER/link errors.
2. **Verify active PM knobs:** Run `sudo sgl-power status` and confirm:
   - `PCIe ASPM` shows `[powersupersave]` (or `[powersave]` under `balanced`).
   - `NVMe nvme0` shows `apst_max_lat=5500us` (or `25000us` in `ultra-battery`) and transitions to `suspended` when idle.
   - `vreg_wwan` / `pcie6` are absent/disabled (Stages 2–4: verify `vreg_wwan` is off).
3. **Measure idle power & RPMH residency (`CXSD` / `AOSD`):**
   - Unplug AC, set a fixed reproducible display brightness (or use `sudo sgl-power ultra-battery`), and capture `sudo sgl-power status` at `t = 0` and `t = 300s` of idle:
     ```sh
     sudo sgl-power status > /tmp/pm-t0.txt
     sudo cat /sys/kernel/debug/qcom_stats/cxsd /sys/kernel/debug/qcom_stats/aosd /sys/kernel/debug/qcom_stats/ddr
     sleep 300
     sudo sgl-power status > /tmp/pm-t300.txt
     sudo cat /sys/kernel/debug/qcom_stats/cxsd /sys/kernel/debug/qcom_stats/aosd /sys/kernel/debug/qcom_stats/ddr
     ```
   - Compute the delta in `Count` and `Accumulated Duration` (divide ticks by `19200000` for seconds, and by `300` for residency percentage during the idle window). Only advance to Stage 3/4 once Stage 2 has zero panel/peripheral regressions.
4. **Test suspend-to-idle (`s2idle`) & wake (Stages 3–4):**
   - Capture `/sys/kernel/debug/qcom_stats/{cxsd,aosd,ddr}` and battery `energy_now` before suspend.
   - Enter `s2idle` (`cat /sys/power/mem_sleep` should list `[s2idle]`; run `sudo systemctl suspend` or `echo mem | sudo tee /sys/power/state`) for 10+ minutes, wake via power button/keyboard, and verify display, Wi-Fi reconnect, NVMe I/O, `qcom_stats` counter growth, and `energy_now` drain rate.
5. **Test AC ↔ battery switching:** Plug and unplug USB-PD while `sgl-power.service` is active and verify `sgl-power status` transitions between `balanced` (AC) and `ultra-battery` (battery).
