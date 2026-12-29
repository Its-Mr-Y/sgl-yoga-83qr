# Experimental CPU, Thermal, GPU & NVMe Overclock Lab (`feat/perf-cpu-gpu-overclock-lab`)

> **Strictly opt-in & unverified on physical hardware.** Nothing in this lab is wired into the default `scripts/mahua.py`, `scripts/hw-kernel.py`, `scripts/full-kernel.py`, or `kas/` builds. [hardware/glymur-lenovo-yoga-slim7x.dts](../hardware/glymur-lenovo-yoga-slim7x.dts) remains completely unmodified (`SHA-256: daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c`).

Target platform: **Lenovo Yoga Slim 7x Gen 11 (83QR)** — Qualcomm Snapdragon X2 Elite **X2E-80-100 (Mahua)** 12-core (`cpu0`–`cpu5` Oryon 2-2 + `cpu6`–`cpu11` Oryon 2-1, Adreno X2-85 `44060000`, PCIe5 NVMe).

---

## 1. Non-Negotiable Hardware & Safety Guardrails

Every artifact in this branch is gated by [scripts/oc-safety-check.py](../scripts/oc-safety-check.py) and [scripts/audit-v12.py](../scripts/audit-v12.py) on five invariants:

1. **12-Core Mahua Topology Only:** X2E-80-100 has Cluster 0 (`cpu0`–`cpu5`, `scmi_perf 0`) and Cluster 1 (`cpu6`–`cpu11`, `scmi_perf 1`). `mahua.dtsi` deletes Cluster 2 (`cpu12`–`cpu17`, `cpu_map_cluster2`, `bwmon_cluster2`, `tsens6`, `tsens7`, `pmcx0102_d_e0`, `pmh0104_i_e0`, `pmh0104_j_e0`, `thermal_cpu_2_*`, `thermal_gpu_3_*`). Overlays or DTBs referencing any deleted node are rejected.
2. **TLMM GPIO 65 EC Reset Protection:** `gpio-reserved-ranges` (`<4 4>, <10 2>, <44 4>, <65 1>`) must stay intact and no active `pinctrl` or `*-gpios` property may claim GPIO 65 (EC reset).
3. **Thermal Critical Shutdown Guard (`<= 115 C`):** Every thermal zone preserves its upstream `115000` mC (`115 C`) `critical` trip. Any DT or overlay setting a critical trip `> 115000` mC, `<= 0` mC, or altering a critical trip type is rejected by `oc-safety-check.py`. Host watchdogs (`sgl-cpu-turbo`, `sgl-gpu-oc-ctl`) default to a `95000` mC (`95 C`) stepdown/abort ceiling and refuse any threshold above `105000` mC (`105 C`).
4. **No Over-Voltage Regulator Edits:** No `regulator-max-microvolt` or `regulator-min-microvolt` may exceed the original Lenovo Yoga Slim 7x Gen 11 board limits.
5. **GPU ACD Droop Mitigation Preserved:** All GPU OPPs `>= 572 MHz` must preserve Qualcomm's authentic `qcom,opp-acd-level` droop codes, `&gmu` must retain `qcom,qmp = <&aoss_qmp>`, and `msm.disable_acd=1` must **never** be used.

---

## 2. Brutally Honest Firmware & Hardware Limits

Linux does **not** have bare-metal control over Qualcomm Snapdragon X2 Elite voltage rails or PLLs. Before testing anything, understand what firmware hard-caps and what Linux actually controls:

### CPU (`scmi-cpufreq.c` vs. CPUCP Firmware)
- In upstream `glymur.dtsi`, CPU nodes have **no** DT `operating-points-v2` table. All CPU DVFS frequencies and power costs come from `scmi_perf: protocol@13` over `pdp0_mbox` (`mailbox@17610000`, `qcom,glymur-cpucp-mbox`) via shared SRAM (`cpu_scp_lpri0` / `cpu_scp_lpri1`).
- In `drivers/cpufreq/scmi-cpufreq.c`:
  - `.set_boost = cpufreq_boost_set_sw` only toggles Linux's software `boost` gate over OPPs that CPUCP firmware already tagged as boost OPPs during discovery (`device_opps_add`). If CPUCP exposes no boost OPPs above stock ceilings, toggling `/sys/devices/system/cpu/cpufreq/boost` does not create higher clocks.
  - `policy->transition_delay_us` comes from `scmi_get_rate_limit()` (firmware fast-channel or domain rate limit), and `scmi_limit_notify_cb` asynchronously enforces firmware `SCMI_EVENT_PERFORMANCE_LIMITS_CHANGED` caps via `freq_qos_update_request()`.
  - **Bottom line:** CPUCP firmware owns silicon V/F curves, current limits, and firmware thermal throttling. Observed stock clocks on 83QR are **3.42 GHz** (Cluster 0) and **4.03 GHz** (Cluster 1) per [HARDWARE-KERNEL.md](HARDWARE-KERNEL.md). What Linux *can* improve is ramp latency (`schedutil` `rate_limit_us=500` or `performance` governor), prime-cluster thread placement (`taskset -c 6-11`), and explicit passive/hot DT cooling-maps so thermal throttling engages smoothly instead of jumping straight into the `115 C` critical shutdown.

### Adreno X2-85 GPU (`44060000` + GMU `x285.0` + XBL/RPMh)
- Upstream `glymur.dtsi` (`gpu_opp_table`) already defines 12 OPPs from `310 MHz` to `1850 MHz`. The top three (`1550 MHz` `TURBO_L3` / level `448` / ACD `0xa8295ffd`, `1700 MHz` `TURBO_L4` / level `452` / ACD `0x88295ffd`, `1850 MHz` `TURBO_L5` / level `456` / ACD `0x88285ffd`) are gated by `opp-supported-hw = <0x7>` or `<0x3>`.
- `yoga-83qr-gpu-oc-exp.dtso` widens `opp-supported-hw = <0xf>` on those three existing Qualcomm OPPs and applies Mahua compatibles (`qcom,adreno-44060000`, `qcom,adreno-gmu-x285.0`).
- **Firmware limits (`a6xx_gmu.c`):**
  - `a6xx_gmu_rpmh_arc_votes_init()` looks up each OPP's `opp-level` in RPMh `cmd_db` ARC tables (`gfx.lvl`, `mx.lvl`, and `gbx.lvl` if present). If XBL/RPMh on X2E-80-100 does not populate `448`/`452`/`456` in `cmd_db` (or clamps the rail internally), GMU probe will reject or clamp those levels regardless of DT `opp-supported-hw`.
  - `a6xx_gmu_acd_probe()` sends `{class: gpu, res: acd, val: ...}` over `gmu->qmp` (`&aoss_qmp`) and loads `qcom,opp-acd-level` into the GMU HFI ACD table. Disabling QMP or ACD leaves high corners unguarded against `di/dt` voltage droop.
  - **Firmware & userspace gap:** Per [HARDWARE-KERNEL.md](HARDWARE-KERNEL.md), default SGL builds do not yet ship `gen80100_sqe.fw` / GMU firmware or Mesa userspace libraries, so `3d00000.gpu` devfreq will not appear until those are provided.

### PCIe5 NVMe (`pcie5` + `pcie5_opp_table`)
- `yoga-83qr-nvme-perf.dtso` sets `max-link-speed = <5>` on `&pcie5` and upgrades `pcie5_opp_table` interconnect/corner votes:
  - `opp-64000000-4` (Gen4 x4): `required-opps = <&rpmhpd_opp_nom>`, `opp-peak-kBps = <7876000 1000000>` (up from `rpmhpd_opp_svs` and `<7876000 1>`).
  - `opp-32000000-5` (Gen5 x1): `opp-peak-kBps = <3938000 500000>`.
  - `opp-64000000-5` (Gen5 x2): `opp-peak-kBps = <7876000 1000000>`.
  - `opp-128000000-5` (Gen5 x4): `required-opps = <&rpmhpd_opp_turbo>` (up from `rpmhpd_opp_nom`), `opp-peak-kBps = <15753000 1000000>`.
- **Hardware limit:** Negotiated link speed and width (`LnkSta`) still depend on the installed NVMe SSD's Gen4/Gen5 capability, signal integrity, and XBL/PHY initialization.

---

## 3. Silicon, Power & Thermal Risks

- **Shared Thin-Chassis Cooling Envelope:** The Yoga Slim 7x Gen 11 is an ultraportable chassis. Running sustained 12-core CPU turbo, high GPU corners (`1550–1850 MHz`), and PCIe Gen5 NVMe traffic simultaneously dumps heat into the same thermal solution.
- **Binning & Voltage Droop Instability:** X2E-80-100 is binned below top SKUs; Qualcomm's `opp-supported-hw` bitmasks (`0x7`/`0x3`) exist to lock out corners a specific silicon bin may not pass at stock voltage. Unlocking `TURBO_L3/L4/L5` can cause GPU shader faults, GMU HFI timeouts, or hard system resets on marginal silicon.
- **Never Disable ACD (`msm.disable_acd=1`):** Removing `qcom,opp-acd-level` or passing `msm.disable_acd=1` removes hardware droop clock-stretching at `>= 572 MHz` and risks immediate crash under transient GPU loads.
- **NVMe & Battery Stress:** Forcing `rpmhpd_opp_turbo` on Gen5 x4 raises power draw and SSD controller temperature, which can trigger SSD internal thermal throttling or link drops on poorly cooled drives.
- **Boot Recovery Risk:** Because the SGL EFI partition boots a single `SGL.EFI` + `YOGA.DTB` + `INITRD.GZ` entry without a boot menu ([HARDWARE-KERNEL.md](HARDWARE-KERNEL.md)), a bad DTB can prevent booting. **Always keep recovery media (`images/sgl-83qr-recovery` or installer USB) ready before swapping `YOGA.DTB`.**

---

## 4. Lab Component Inventory

| Component | Path | Purpose |
| --- | --- | --- |
| Thermal headroom overlay | [hardware/overlays/yoga-83qr-thermal-headroom.dtso](../hardware/overlays/yoga-83qr-thermal-headroom.dtso) | Adds `90 C` passive (`cpufreq` `cooling-maps`) + `98 C` hot trips on all 24 active CPU zones (`tsens0`, `tsens2`) and `85 C` passive cooling-maps on `gpuss-{2,3,4}-thermal` (below `mahua.dtsi`'s `90 C` `hot` trip); preserves `115000` mC critical trips. |
| GPU speedbin overlay | [hardware/overlays/yoga-83qr-gpu-oc-exp.dtso](../hardware/overlays/yoga-83qr-gpu-oc-exp.dtso) | Sets Mahua `&gpu`/`&gmu` compatibles and unlocks `1550/1700/1850 MHz` (`opp-supported-hw = <0xf>`) with authentic `TURBO_L3/L4/L5` levels and ACD codes. |
| PCIe5 NVMe overlay | [hardware/overlays/yoga-83qr-nvme-perf.dtso](../hardware/overlays/yoga-83qr-nvme-perf.dtso) | Asserts `max-link-speed = <5>` on `&pcie5` and raises `pcie5_opp_table` `required-opps` and `opp-peak-kBps`. |
| Opt-in kernel fragment | [kernel/perf-overclock-lab.txt](../kernel/perf-overclock-lab.txt) | Built-in `ARM_SCMI_CPUFREQ`, `CPU_FREQ_GOV_{PERFORMANCE,SCHEDUTIL,USERSPACE}`, `QCOM_TSENS`, `THERMAL_GOV_{STEP_WISE,POWER_ALLOCATOR}`, `THERMAL_WRITABLE_TRIPS`, `PM_DEVFREQ`, `DEVFREQ_GOV_PERFORMANCE`, `QCOM_ICC_BWMON`, `MQ_IOSCHED_KYBER`, and parent dependencies. |
| Opt-in kas & Yocto fragment | [kas/yoga-83qr-perf-lab.yml](../kas/yoga-83qr-perf-lab.yml), [yoga-83qr-perf-lab.cfg](../meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-perf-lab.cfg), [linux-yocto_%.bbappend](../meta-sgl-lenovo-glymur/recipes-kernel/linux/linux-yocto_%.bbappend) | Opt-in kas profile (`SGL_PERF_LAB = "1"`) adding `util-linux-taskset` on graphical roots and conditionally applying the built-in `=y` `linux-yocto` fragment when `virtual/kernel` is overridden. |
| DTB/DTSO safety auditor | [scripts/oc-safety-check.py](../scripts/oc-safety-check.py) | Compiles/merges `.dtso`/`.dtbo`/`.dtb` and enforces all 5 hardware invariants. |
| CPU tuning CLI | [host/tuning/sgl-cpu-turbo](../host/tuning/sgl-cpu-turbo) | Controls `cpufreq/boost`, `schedutil` `rate_limit_us`, `performance` governor, `cluster0`/`cluster1` affinity (`taskset`), and `<= 95 C` thermal watchdog. |
| GPU tuning CLI | [host/tuning/sgl-gpu-oc-ctl](../host/tuning/sgl-gpu-oc-ctl) | Controls Adreno devfreq `min_freq`/`max_freq`/`governor`, `bench-guard`, and `<= 95 C` thermal abort back to `<= 1350 MHz`. |
| Host tuning notes | [host/tuning/README-OC.md](../host/tuning/README-OC.md) | Quick reference for `sgl-cpu-turbo` and `sgl-gpu-oc-ctl`. |
| Unit & safety test suite | [tests/test_overclock_lab.py](../tests/test_overclock_lab.py) | `unittest` suite covering `oc-safety-check.py` positive/negative cases, `dtc`+`fdtoverlay` stacking, and mock-sysfs host CLI behavior. |

---

## 5. Building, Auditing & Applying Overlays

1. **Pre-flight audit on the repo overlays (compiles with `cpp-13` + `dtc`, merges via `fdtoverlay` onto the v7.4 Mahua base DTB, and verifies all 5 invariants):**
   ```sh
   python3 scripts/oc-safety-check.py hardware/overlays/*.dtso --ref v7.4
   python3 -m unittest tests/test_overclock_lab.py -v
   ```
2. **Compile `.dtso` -> `.dtbo` against your target kernel tree headers (`$KSRC`) and stack onto a *copy* of your working `YOGA.DTB`:**
   ```sh
   for ov in yoga-83qr-thermal-headroom yoga-83qr-nvme-perf yoga-83qr-gpu-oc-exp; do
     cpp-13 -nostdinc -I "$KSRC/arch/arm64/boot/dts/qcom" -I "$KSRC/include" \
       -undef -D__DTS__ -x assembler-with-cpp \
       "hardware/overlays/${ov}.dtso" -o "/tmp/${ov}.pp"
     dtc -I dts -O dtb -@ -i "$KSRC/arch/arm64/boot/dts/qcom" \
       -o "/tmp/${ov}.dtbo" "/tmp/${ov}.pp"
   done

   fdtoverlay -i YOGA.DTB -o YOGA-OC.DTB \
     /tmp/yoga-83qr-thermal-headroom.dtbo \
     /tmp/yoga-83qr-nvme-perf.dtbo \
     /tmp/yoga-83qr-gpu-oc-exp.dtbo

   python3 scripts/oc-safety-check.py /tmp/YOGA-OC.DTB --base YOGA.DTB
   ```
   Test overlays **one at a time** (thermal headroom first, then NVMe, then GPU OC) before stacking all three.

---

## 6. Step-by-Step Physical Validation Playbook (Yoga 83QR)

Perform these steps on a **USB live/recovery boot first**, keeping your known-good internal ESP untouched until every phase passes.

### Phase 0 — Recovery & Baseline Capture
1. Verify you can boot from your `images/sgl-83qr-recovery` or installer USB stick.
2. Back up `SGL.EFI`, `YOGA.DTB`, and `INITRD.GZ` from the ESP.
3. On stock boot, record baseline readings:
   ```sh
   sudo ./host/tuning/sgl-cpu-turbo status
   cat /sys/devices/system/cpu/cpufreq/policy*/scaling_available_frequencies
   grep . /sys/class/thermal/thermal_zone*/{type,temp}
   lspci -vv -s "$(lspci -D | awk '/Non-Volatile/{print $1; exit}')" | grep -E 'LnkCap|LnkSta'
   ```

### Phase 1 — Thermal Headroom Overlay + CPU Boost & Affinity
1. Boot with `yoga-83qr-thermal-headroom.dtbo` applied (and optionally a kernel built with `kernel/perf-overclock-lab.txt`).
2. Confirm 12 CPUs (`cpu0`–`cpu11`), no `tsens` probe errors in `dmesg`, and passive/hot trips present:
   ```sh
   grep . /sys/class/thermal/thermal_zone*/trip_point_*_{type,temp} | head -n 40
   ```
3. Run `sgl-cpu-turbo enable --watch` in one terminal while running a single-cluster and all-core load in another:
   ```sh
   sudo ./host/tuning/sgl-cpu-turbo enable --rate-limit-us 500 --watch
   # In second shell:
   ./host/tuning/sgl-cpu-turbo pin cluster1 -- taskset -p $$
   ```
4. **Pass criteria:** No sudden critical thermal shutdown; `sgl-cpu-turbo` steps down cleanly if any sensor exceeds `95 C`; check whether `scaling_boost_frequencies` / `cpuinfo_max_freq` exposes anything beyond stock `3.42 / 4.03 GHz`.

### Phase 2 — PCIe5 NVMe Tuning (`yoga-83qr-nvme-perf.dtbo`)
1. Stack `yoga-83qr-nvme-perf.dtbo` and verify NVMe enumerates cleanly with no AER / link-down errors in `dmesg`.
2. Check negotiated `LnkSta` (`Speed 32GT/s` Gen5 vs `16GT/s` Gen4) and test `kyber` scheduler (`echo kyber | sudo tee /sys/block/nvme0n1/queue/scheduler`) under sustained sequential/random I/O while watching NVMe composite temperature (`nvme smart-log` or `hwmon`).

### Phase 3 — Experimental Adreno GPU Speedbin Unlock (`yoga-83qr-gpu-oc-exp.dtbo`)
1. **Prerequisite:** Kernel + `gen80100_sqe.fw` / GMU firmware + Mesa/DRM stack where `/sys/class/devfreq/*3d00000*` probes at stock `<= 1350 MHz` first.
2. Apply `yoga-83qr-gpu-oc-exp.dtbo` (do **not** set `msm.disable_acd=1`) and inspect `dmesg` for any `a6xx_gmu` ARC vote errors (`Level 448/452/456 not found in the RPMh list`) or AOSS QMP ACD probe errors (`Failed to send ACD state to AOSS`).
3. Inspect visible OPPs and step up one corner at a time under `bench-guard`:
   ```sh
   sudo ./host/tuning/sgl-gpu-oc-ctl status
   sudo ./host/tuning/sgl-gpu-oc-ctl bench-guard --min 1550M --max 1550M --governor performance -- <gpu-bench>
   sudo ./host/tuning/sgl-gpu-oc-ctl bench-guard --min 1700M --max 1700M --governor performance -- <gpu-bench>
   sudo ./host/tuning/sgl-gpu-oc-ctl bench-guard --min 1850M --max 1850M --governor performance -- <gpu-bench>
   ```
4. **Abort criteria:** Any GPU fault/reset in `dmesg`, visual artifacts, GMU crash, or thermal abort above `95 C`. Do not persist `1700` or `1850 MHz` if unstable; drop back to `sgl-gpu-oc-ctl reset` or remove `yoga-83qr-gpu-oc-exp.dtbo`.

### Rollback
- **Runtime:** `sudo sgl-cpu-turbo stock` and `sudo sgl-gpu-oc-ctl reset`.
- **Boot:** Restore your backed-up stock `YOGA.DTB` (and stock `SGL.EFI` if you built a custom kernel).

---

## 7. Honest Verification Status

| Check | Status | Notes / Scope |
| --- | --- | --- |
| Reference `hardware/glymur-lenovo-yoga-slim7x.dts` SHA-256 unchanged | **Verified** | Checked programmatically (`daa28046...`). |
| `cpp-13` + `dtc` compilation of all 3 `.dtso` overlays (`v7.4` ref) | **Verified** | Executed via `oc-safety-check.py`, `verify_branch.py`, and `tests/test_overclock_lab.py`. |
| `fdtoverlay` single + stacked merge onto Mahua base DTB + `audit-v12.py` | **Verified** | Verified 12-CPU topology, GPIO 65 reservation, 34 shared-address pairs, and all patched DT nodes. |
| `oc-safety-check.py` negative rejection tests (`>115 C`/`>120 C` trips, over-voltage, missing GPIO 65, stripped ACD, cluster-2 phantoms) | **Verified** | Tested in `tests/test_overclock_lab.py` with synthetic `.dtb`/`.dtbo` and `.dtso` inputs. |
| `sgl-cpu-turbo` & `sgl-gpu-oc-ctl` syntax + mock-sysfs stepdown/abort | **Verified** | `bash -n`, `--help`, and simulated `SGL_SYSFS_ROOT` tests (including `>95 C` trips) pass. |
| Physical Yoga 83QR CPUCP boost headroom above `3.42 / 4.03 GHz` | **Not verified** | No physical Yoga Slim 7x Gen 11 (83QR) hardware test run on this branch. |
| Physical Adreno X2-85 `TURBO_L3/L4/L5` (`1550/1700/1850 MHz`) stability & RPMh ARC table support | **Not verified** | Default SGL builds also lack `gen80100_sqe.fw`/GMU firmware and Mesa userspace; untested on physical silicon. |
| Physical PCIe5 NVMe Gen5 link training & thermal soak | **Not verified** | Not tested on physical NVMe hardware in the 83QR chassis. |
