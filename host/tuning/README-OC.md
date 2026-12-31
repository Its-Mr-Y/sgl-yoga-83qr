# Experimental CPU, Thermal, GPU & NVMe Overclock Lab (`feat/perf-cpu-gpu-overclock-lab`)

**Strictly opt-in.** Nothing in this lab is wired into the default `scripts/mahua.py`, `scripts/full-kernel.py`, or `kas/yoga-83qr*.yml` builds, and [hardware/glymur-lenovo-yoga-slim7x.dts](../../hardware/glymur-lenovo-yoga-slim7x.dts) remains completely unmodified (`SHA-256: daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c`).

Target machine: **Lenovo Yoga Slim 7x Gen 11 (83QR)** — Qualcomm Snapdragon X2 Elite **X2E-80-100 (Mahua)** 12-core (`cpu0`–`cpu5` Oryon 2-2 + `cpu6`–`cpu11` Oryon 2-1, Adreno X2-85 `44060000`, PCIe5 NVMe).

---

## Hardware & Safety Guardrails

1. **12-Core Mahua Topology Only:** Cluster 2 (`cpu12`–`cpu17`, `tsens6`, `tsens7`, `pmcx0102_d_e0`, `pmh0104_{i,j}_e0`) does not exist on X2E-80-100 and is never referenced.
2. **EC Reset Protection:** TLMM `gpio-reserved-ranges` (`<4 4>, <10 2>, <44 4>, <65 1>` — protecting GPIO 65 EC reset) is never modified or weakened.
3. **Thermal Critical Shutdown Guard (`<= 115 C`):** Every thermal zone preserves its upstream `115000` mC (115 C) critical shutdown trip. Both host utilities enforce a default **95 C (`95000` mC)** software stepdown/abort ceiling and refuse watchdog thresholds above `105000` mC.
4. **Hardware-Honest Power & Clocks:**
   - **CPU (`scmi-cpufreq`):** CPUCP firmware owns hardware voltage/frequency ceilings (observed stock max on 83QR: **3.42 GHz** Cluster 0 / **4.03 GHz** Cluster 1 per [HARDWARE-KERNEL.md](../../docs/HARDWARE-KERNEL.md)). `sgl-cpu-turbo` toggles Linux's `cpufreq/boost` switch, `schedutil` `rate_limit_us=500`, governor selection, and cluster affinity within firmware-advertised SCMI OPPs.
   - **GPU (Adreno X2-85 `44060000`):** `yoga-83qr-gpu-oc-exp.dtso` never invents microvolts and never sets `msm.disable_acd=1`. It keeps `&gmu` `qcom,qmp = <&aoss_qmp>;` intact and unlocks Qualcomm's own `1550 / 1700 / 1850 MHz` (`TURBO_L3` / `TURBO_L4` / `TURBO_L5`) OPPs already defined in upstream `glymur.dtsi` with their authentic `opp-level` (`448` / `452` / `456`) and `qcom,opp-acd-level` droop codes.

---

## Lab Components

### 1. Device Tree Overlays ([hardware/overlays/](../../hardware/overlays/))

| Overlay | Target | Purpose |
| --- | --- | --- |
| [yoga-83qr-thermal-headroom.dtso](../../hardware/overlays/yoga-83qr-thermal-headroom.dtso) | `&thermal_zones` | Adds 90 C `passive` (`cpufreq` `cooling-maps`) and 98 C `hot` trips to all 24 active Mahua CPU zones (`cpu-0-0-0-thermal`..`cpu-1-5-1-thermal`), and closes the `gpuss-{2,3,4}-thermal` 85 C passive cooling-map gap on `&gpu` (below `mahua.dtsi`'s 90 C `hot` trip). Preserves `115000` mC critical trips. |
| [yoga-83qr-gpu-oc-exp.dtso](../../hardware/overlays/yoga-83qr-gpu-oc-exp.dtso) | `&gpu`, `&gmu`, `&gpu_opp_table` | Sets Mahua compatibles (`qcom,adreno-44060000`, `qcom,adreno-gmu-x285.0`) and widens `opp-supported-hw = <0xf>` on `opp-1550000000`, `opp-1700000000`, and `opp-1850000000` while preserving Qualcomm's `TURBO_L3/L4/L5` levels and ACD codes. |
| [yoga-83qr-nvme-perf.dtso](../../hardware/overlays/yoga-83qr-nvme-perf.dtso) | `&pcie5`, `&pcie5_opp_table` | Asserts `max-link-speed = <5>` on `&pcie5` and raises Gen4 x4 / Gen5 x1/x2/x4 `required-opps` (`rpmhpd_opp_nom` / `rpmhpd_opp_turbo`) and `opp-peak-kBps` interconnect votes. |

Apply overlays manually to a test copy of your compiled Mahua DTB using `fdtoverlay` (never overwrite your only known-good `YOGA.DTB` without keeping recovery media):

```sh
# Precompile .dtso -> .dtbo with Linux kernel headers, then stack onto a copy of YOGA.DTB:
fdtoverlay -i YOGA.DTB -o YOGA-OC.DTB \
  yoga-83qr-thermal-headroom.dtbo \
  yoga-83qr-gpu-oc-exp.dtbo \
  yoga-83qr-nvme-perf.dtbo
```

### 2. Opt-In Kernel Config Fragment ([kernel/perf-overclock-lab.txt](../../kernel/perf-overclock-lab.txt))

Enables built-in `ARM_SCMI_CPUFREQ`, `CPU_FREQ_GOV_{PERFORMANCE,SCHEDUTIL,USERSPACE}`, `QCOM_TSENS`, `THERMAL_GOV_{STEP_WISE,POWER_ALLOCATOR}`, `THERMAL_WRITABLE_TRIPS`, `PM_DEVFREQ`, `DEVFREQ_GOV_PERFORMANCE`, `QCOM_ICC_BWMON`, and `MQ_IOSCHED_KYBER` when explicitly passed to a custom kernel build.

### 3. Host Tuning Utilities

Install to `/usr/local/bin/` (`chmod 755`):

#### [`sgl-cpu-turbo`](sgl-cpu-turbo)
Controls SCMI boost, `schedutil` latency (`rate_limit_us=500`), `performance` vs `schedutil`, Mahua cluster pinning, and thermal stepdown:

```sh
sudo sgl-cpu-turbo status
sudo sgl-cpu-turbo boost on
sudo sgl-cpu-turbo schedutil 500
sudo sgl-cpu-turbo enable --watch          # boost=1, schedutil rate_limit_us=500, thermal guard <= 95 C
sudo sgl-cpu-turbo pin cluster1 -- <cmd>   # pin workload to prime Oryon 2-1 cores (cpu6-11)
sudo sgl-cpu-turbo pin cluster0 -- <cmd>   # pin workload to Oryon 2-2 cores (cpu0-5)
sudo sgl-cpu-turbo watchdog                # standalone stepdown daemon if any thermal_zone > 95 C
sudo sgl-cpu-turbo stock                   # restore baseline/stock CPU settings (boost=0)
```

#### [`sgl-gpu-oc-ctl`](sgl-gpu-oc-ctl)
Inspects and sets Adreno X2-85 devfreq min/max frequencies and governor with automatic thermal abort above 95 C:

```sh
sudo sgl-gpu-oc-ctl status
sudo sgl-gpu-oc-ctl set --max 1700M --governor msm-adreno-tz
sudo sgl-gpu-oc-ctl bench-guard --min 1550M --max 1850M --governor performance -- <cmd>
sudo sgl-gpu-oc-ctl watchdog                # standalone abort to <= 1350 MHz if any thermal_zone > 95 C
sudo sgl-gpu-oc-ctl reset                   # restore saved baseline or <= 1350 MHz stock ceiling
```

---

## Verification Status (Honest Scope)

### Verified Locally (Static / Build / Simulation)
- `hardware/glymur-lenovo-yoga-slim7x.dts` SHA-256 unchanged (`daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c`).
- All three `.dtso` overlays compile cleanly with `cpp-13` + `dtc`, apply cleanly with `fdtoverlay` onto the Mahua base DTB, and pass `audit-v12` (12-CPU Mahua layout, TLMM GPIO 65 EC reset reservation, no phantom cluster 2 PMICs, thermal critical trips `<= 115000` mC, regulator voltage sanity).
- `sgl-cpu-turbo` and `sgl-gpu-oc-ctl` pass `bash -n` syntax checks and mock-sysfs functional tests (boost/governor/`rate_limit_us`/cluster-pinning, devfreq OPP validation, and `> 95 C` thermal auto-stepdown/abort).
- Repository `unittest` suite passes.

### NOT Verified on Physical Yoga 83QR Hardware
- **Physical thermal behavior & silicon headroom:** Actual sustained clocks, chassis skin temperatures, and stability at `TURBO_L3/L4/L5` (`1550/1700/1850 MHz`) have **not** been tested on physical Lenovo Yoga Slim 7x Gen 11 (83QR) hardware.
- **CPUCP firmware boost ceiling:** Whether Qualcomm CPUCP firmware exposes additional SCMI boost OPPs above the observed 3.42 / 4.03 GHz on retail 83QR units is unverified on-device.
- **Adreno GPU probe & userspace:** Per [HARDWARE-KERNEL.md](../../docs/HARDWARE-KERNEL.md), default SGL builds lack `gen80100_sqe.fw` / GMU firmware and GPU userspace libraries; `sgl-gpu-oc-ctl` requires a kernel and firmware stack where the Adreno devfreq node (`3d00000.gpu`) probes.
- **PCIe5 NVMe Gen5 link stability:** Raising `&pcie5_opp_table` votes has not been benchmarked or thermal-soaked on a physical Gen5 SSD inside the 83QR chassis.
