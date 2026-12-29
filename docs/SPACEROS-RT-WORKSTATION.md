# Space ROS Real-Time Mission Workstation (`yoga-83qr`)

**No flight qualification or physical hardware RT validation has been performed.** All verification on this branch is limited to static checks, YAML and BitBake recipe syntax validation, POSIX shell and Python unit tests against synthetic sysfs/procfs fixtures, host-side `sgl-rt-jitter-check.py` smoke execution, and `cpp-13` + `dtc` + `fdtoverlay` + `audit-v12.py` compilation/auditing against the pinned Linux v7.4 Mahua DTB. Physical Lenovo Yoga Slim 7x Gen 11 (83QR) boot, BitBake builds of the new workstation targets, live GICv3 IRQ migration, SCMI DVFS transitions, and real-time latency bounds remain untested on hardware.

This document describes the authentic Linux Foundation Space Grade Linux (`meta-sgl-lenovo-glymur` + `kas/`) workstation profiles, deterministic core partitioning, real-time kernel fragment and device-tree overlay, runtime partitioning utilities, and mission-readiness hardware verification tool for the Lenovo Yoga Slim 7x Gen 11 (83QR, Qualcomm Snapdragon X2 Elite X2E-80-100 Mahua).

---

## 1. Mahua 12-Core Asymmetric Hardware Partition

In the pinned Linux v7.4 device-tree sources (`glymur.dtsi` and `mahua.dtsi`) and `scripts/mahua.py`, the X2E-80-100 Mahua silicon exposes two 6-core Oryon clusters while deleting Cluster 2 (`cpu12`–`cpu17`, `cluster2_pd`, `bwmon_cluster2`, `tsens6`, `tsens7`) and six absent PMIC/thermal nodes:

| Cluster | Linux CPUs | DT Nodes (MPIDR) | Core IP & Capacity | Shared L2 / Perf / Domain | Assigned Role |
| --- | --- | --- | --- | --- | --- |
| Cluster 0 | `0-5` | `cpu@0`–`cpu@500` | `qcom,oryon-2-2` (`1024` DMIPS/MHz, up to 3.42 GHz in prior [hardware trial](HARDWARE-KERNEL.md)) | `&l2_0`, `<&scmi_perf 0>`, `&cluster0_pd`, `&bwmon_cluster0` | Linux housekeeping, systemd, non-RT IRQs |
| Cluster 1 | `6-11` | `cpu@10000`–`cpu@10500` | `qcom,oryon-2-1` (`1372` DMIPS/MHz, up to 4.03 GHz in prior [hardware trial](HARDWARE-KERNEL.md)) | `&l2_1`, `<&scmi_perf 1>`, `&cluster1_pd`, `&bwmon_cluster1` | Isolated real-time loops (Space ROS, NASA cFS, F Prime) |

Because Cluster 1 has an independent shared L2 cache (`&l2_1`), SCMI performance domain (`<&scmi_perf 1>`), and PSCI cluster domain (`&cluster1_pd`), isolating CPUs `6-11` decouples flight-software execution loops from Cluster 0 OS cache churn and housekeeping interrupts.

### Preserved Safety Invariants

- **Unmodified Board DTS:** `hardware/glymur-lenovo-yoga-slim7x.dts` remains unmodified (`sha256`: `daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c`).
- **TLMM GPIO 65 EC Reset Reservation:** `&tlmm` (`pinctrl@f100000`) retains `gpio-reserved-ranges = <4 4>, <10 2>, <44 4>, <65 1>` untouched.
- **Thermal Critical Ceiling:** `tsens0`–`tsens5` critical trip points remain at or below `115000` mC (`115` C).
- **Zero Proprietary Firmware in Git:** No `.mbn`, `.elf`, `.fw`, `.tlv`, or compiled `.dtb`/`.dtbo` binaries are committed.

---

## 2. Modular Kas Profiles

Two modular `kas` profiles extend the existing `kas/yoga-83qr-luks-desktop.yml` chain without inheriting upstream QEMU `kas/common.yml` development login policies:

1. **`kas/yoga-83qr-hw-full.yml`** (includes `kas/yoga-83qr-luks-desktop.yml`):
   - Sets `target: [sgl-yoga-hw-full]`, `SGL_WORKSTATION_PROFILE = "hw-full"`, and `IMAGE_FSTYPES:pn-sgl-yoga-hw-full = "ext4 tar.gz"`.
   - Appends `bluetooth alsa` to `DISTRO_FEATURES` and `bluetooth alsa rtc` to `MACHINE_FEATURES`.
2. **`kas/yoga-83qr-spaceros-rt.yml`** (includes `kas/yoga-83qr-hw-full.yml`):
   - Sets `target: [sgl-yoga-spaceros-rt]`, `SGL_WORKSTATION_PROFILE = "spaceros-rt"`, `IMAGE_FSTYPES:pn-sgl-yoga-spaceros-rt = "ext4 tar.gz"`.
   - Sets `SGL_HOUSEKEEPING_CPUS = "0-5"`, `SGL_REALTIME_CPUS = "6-11"`, `SGL_RT_DT_OVERLAY = "hardware/overlays/yoga-83qr-spaceros-rt.dtso"`, and `DISTRO_FEATURES:append = " pam"`.
   - Documents the reference RT kernel command line in `SGL_RT_CMDLINE`:

```text
isolcpus=nohz,domain,managed_irq,6-11 nohz_full=6-11 rcu_nocbs=6-11 irqaffinity=0-5 preempt=full threadirqs
```

In keeping with `meta-sgl-lenovo-glymur/conf/machine/yoga-83qr.conf` (`PREFERRED_PROVIDER_virtual/kernel = "linux-dummy"`), the external ARM64 kernel, Mahua DTB/DTBO, EFI stub, and radio/DSP firmware remain outside BitBake and outside Git. Matching image recipes (`meta-sgl-lenovo-glymur/recipes-core/images/sgl-yoga-hw-full.bb` and `sgl-yoga-spaceros-rt.bb`) are defined to install `sgl-mission-check` and workstation runtime packages, though they have not yet been built with `kas build`.

---

## 3. RT Kernel Fragment & Device-Tree Overlay

### Kernel Fragment (`kernel/spaceros-rt.txt`, `meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-spaceros-rt.cfg`)

Layered atop the monolithic built-in `hw-full` configuration (`CONFIG_MODULES` disabled, no `=m` modules):

- **Preemption:** `CONFIG_PREEMPT=y` and `CONFIG_PREEMPT_DYNAMIC=y` (selecting full preemption at boot via `preempt=full`), with `CONFIG_PREEMPT_NONE`, `CONFIG_PREEMPT_VOLUNTARY`, and `CONFIG_PREEMPT_RT` disabled so existing monolithic Qualcomm drivers do not encounter untested sleeping-spinlock semantics.
- **CPU Isolation & Tickless:** `CONFIG_CPU_ISOLATION=y`, `CONFIG_NO_HZ_FULL=y` (with `CONFIG_HZ_PERIODIC`, `CONFIG_NO_HZ_IDLE`, and `CONFIG_TICK_CPU_ACCOUNTING` disabled to avoid Kconfig `choice` conflicts against arm64 `defconfig`), `CONFIG_RCU_NOCB_CPU=y` (`CONFIG_RCU_NOCB_CPU_DEFAULT_ALL` disabled), and `CONFIG_HIGH_RES_TIMERS=y`.
- **Asymmetric Cluster Scheduling & IPC:** `CONFIG_SCHED_MC=y`, `CONFIG_SCHEDSTATS=y`, `CONFIG_CGROUPS=y`, `CONFIG_CPUSETS=y` (`CONFIG_RT_GROUP_SCHED` disabled), `CONFIG_NET=y`, `CONFIG_POSIX_MQUEUE=y`.
- **Mahua DVFS, BWMON, Watchdog, & Runtime Verification:** `CONFIG_CPU_FREQ=y`, `CONFIG_CPU_FREQ_GOV_PERFORMANCE=y`, `CONFIG_CPU_FREQ_GOV_SCHEDUTIL=y`, `CONFIG_ARM_SCMI_PROTOCOL=y`, `CONFIG_ARM_SCMI_CPUFREQ=y`, `CONFIG_QCOM_CPUCP_MBOX=y`, `CONFIG_QCOM_ICC_BWMON=y`, `CONFIG_WATCHDOG=y`, `CONFIG_QCOM_WDT=y`, `CONFIG_IKCONFIG=y`, `CONFIG_IKCONFIG_PROC=y`.

These symbols must still be checked with `make ARCH=arm64 olddefconfig` against the pinned Linux v7.4 tree before building a bootable kernel image. Note also that `kernel/yoga83qr.cfg` sets `CONFIG_CMDLINE_FORCE=y`; external RT kernel builds must either embed the RT flags in `CONFIG_CMDLINE` or disable `CONFIG_CMDLINE_FORCE` if supplying `SGL_RT_CMDLINE` via the bootloader.

### Device-Tree Overlay (`hardware/overlays/yoga-83qr-spaceros-rt.dtso`)

Applied at build/staging time onto `mahua-lenovo-yoga-slim7x.dtb` via `fdtoverlay`:

- Disables deep cluster and system-domain sleep states (`&cluster_cl5` at 2000+2000 us latency and `&domain_ss3` at 2800+4400 us latency) while retaining per-CPU retention (`&cpu_c4`, 180+320 us) for thermal headroom.
- Disables unused WWAN PCIe nodes (`&pcie6` and `&pcie6_phy`).
- Enables the APSS KPSS hardware watchdog (`/soc@0/watchdog@17600000`, `status = "okay"`, `timeout-sec = <30>`).
- Adds non-intrusive partition metadata under `/chosen` (`sgl,mission-profile = "spaceros-rt"`, `sgl,housekeeping-cpus = "0-5"`, `sgl,realtime-cpus = "6-11"`).

---

## 4. Runtime Partitioning, Jitter Probe, and Mission Verification

### Cluster & IRQ Partitioning (`host/rt/sgl-rt-partition`)

POSIX shell helper that inspects isolation/IRQ state (`--status`), previews or steers `default_smp_affinity` (`03f`) and mutable `/proc/irq/*/smp_affinity_list` entries to Cluster 0 (`0-5`) with `--steer-irqs`, optionally sets Cluster 1 `scaling_governor` (`--governor performance`), and launches flight software pinned to Cluster 1 via `taskset -c 6-11 chrt -f 80 <cmd>`. See [host/rt/README.md](../host/rt/README.md) for usage examples.

### Monotonic Wake-Up Jitter Probe (`host/rt/sgl-rt-jitter-check.py`)

Pure-Python `cyclictest`-style periodic `CLOCK_MONOTONIC` latency probe using `libc` `clock_nanosleep(TIMER_ABSTIME)` when available (with a relative `time.sleep` fallback), optional CPU affinity (`--cpus`), `SCHED_FIFO` priority (`--prio`), `mlockall` (`--mlock`), strict RT enforcement (`--require-rt`), and pass/fail threshold (`--max-threshold-us`). Emits JSON with `min_us`, `p50_us`, `p95_us`, `p99_us`, `max_us`, `mean_us`, `overruns`, and `passed`.

### Mission-Readiness Tool (`meta-sgl-lenovo-glymur/recipes-core/sgl-mission-check/`)

Installs `/usr/sbin/sgl-mission-check` as an additive runtime verification tool without modifying the VM-only PID 1 smoke test (`/usr/sbin/sgl-system-check`). Supports `--profile auto|hw-full|spaceros-rt`, `--rt`, `--strict`, and `--json`, checking seven subsystems:

1. `mahua-topology`: `aarch64`, `lenovo,yoga-slim7x-gen11` + `qcom,mahua`, SMBIOS `83QR`, 12 DT CPUs (6 in Cluster 0 + 6 in Cluster 1 + 0 in Cluster 2), `0-11` online, and TLMM GPIO 65 EC reset reservation.
2. `clock-sync`: `arch_sys_counter`, `/sys/class/rtc/rtc*`, valid epoch, and NTP/timesyncd/chronyc status.
3. `luks-root`: active `CRYPT-LUKS2-*` device-mapper root (`ext4`).
4. `thermal-margins`: `thermal_zone*` critical trips `<= 115000` mC and margin above critical/hot trips.
5. `power-supply`: AC/USB-PD online state and battery charge thresholds.
6. `wdt-status`: `/sys/class/watchdog/watchdog*` presence, state, and `/dev/watchdog*`.
7. `rt-isolation`: `isolated`, `nohz_full`, `rcu_nocbs=`, `irqaffinity=`, `preempt=full`, `threadirqs`, Cluster 1 governor, POSIX mqueue, and optional `/proc/config.gz` checks.

---

## 5. Verification Status & Honest Gaps

| Verification Scope | Status | Evidence / Details |
| --- | --- | --- |
| Kas YAML profile structure & include chain | **Verified (static)** | `tests/test_spaceros_rt.py` (`TestKasProfiles`) parses `yoga-83qr-hw-full.yml`, `yoga-83qr-spaceros-rt.yml`, and the full include chain back to `kas/yoga-83qr.yml` via `PyYAML`. |
| RT kernel fragment consistency | **Verified (static)** | `tests/test_spaceros_rt.py` (`TestRtKernelConfig`) matches every symbol in `kernel/spaceros-rt.txt` to `yoga-83qr-spaceros-rt.cfg` and enforces `CONFIG_MODULES` / `CONFIG_PREEMPT_RT` disabled. |
| Yocto `.bb` / `.bbappend` syntax & LF check | **Verified (static)** | `tests/test_spaceros_rt.py` (`TestYoctoRecipes`) checks LF endings, brace balance, local `require` / `SRC_URI` targets, and compiles inline `python sgl_*()` hooks. |
| `sgl-rt-partition` & `sgl-mission-check` | **Verified (synthetic fixtures)** | `sh -n`, `--help`, dry-run/write IRQ steering, and 7-check `--json --strict` pass/fail runs against temporary sysfs/procfs directories in `tests/test_spaceros_rt.py`. |
| `sgl-rt-jitter-check.py` | **Verified (host smoke + unit)** | Helper unit tests and short `--samples 8 --interval-us 1000` execution producing valid JSON in WSL/Linux host environment (not RT-tuned hardware). |
| `yoga-83qr-spaceros-rt.dtso` compile & merge | **Verified (`dtc` + `fdtoverlay`)** | Compiled with `cpp-13` + `dtc -@`, merged onto Linux v7.4 Mahua base DTB via `fdtoverlay`, and audited with `scripts/audit-v12.py` (12 CPUs, GPIO 65 reservation, 34 shared-address pairs, thermal trips `<= 115000` mC). |
| Full `kas build` / `olddefconfig` | **Not verified** | `sgl-yoga-hw-full` and `sgl-yoga-spaceros-rt` image recipes (`sgl-yoga-hw-full.bb`, `sgl-yoga-spaceros-rt.bb`) pass static/hook tests, but full `kas build` and external Linux v7.4 RT kernel `olddefconfig` builds have not been executed. |
| Physical Yoga 83QR boot, IRQ steering & RT latency | **Not verified** | No physical 83QR boot, live GICv3 IRQ migration, `scmi_perf` DVFS behavior, `SCHED_FIFO` jitter measurement, Space ROS / cFS / F Prime execution, or flight qualification has been run. |
