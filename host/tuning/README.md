# Memory bandwidth & LPDDR5X BWMON tuning

Tools and persistent configuration for enabling and benchmarking the Qualcomm Mahua (`X2E-80-100`, 32 GiB LPDDR5X) CPU-to-DDR bandwidth scaling stack, ZRAM compressed swap, Transparent Huge Pages, and VM reclaim tuning on Space Grade Linux (`sgl-yoga-83qr`).

| File | Installed as |
| --- | --- |
| `host/tuning/90-sgl-vm-perf.conf` | `/etc/sysctl.d/90-sgl-vm-perf.conf` |
| `host/tuning/sgl-mem-tune` | `/usr/local/bin/sgl-mem-tune` (0755) |
| `host/bench/sgl-mem-bench` | `/usr/local/bin/sgl-mem-bench` (0755) |

Related branch artifacts:

- Kernel Kconfig symbols: [kernel/ram-bwmon.txt](../../kernel/ram-bwmon.txt) (`CONFIG_QCOM_ICC_BWMON`, `CONFIG_PM_DEVFREQ`, `CONFIG_ZRAM`, `CONFIG_TRANSPARENT_HUGEPAGE`, `CONFIG_LRU_GEN_ENABLED`)
- Performance BWMON DT overlay: [hardware/overlays/yoga-83qr-bwmon-perf.dtso](../../hardware/overlays/yoga-83qr-bwmon-perf.dtso)
- Experimental high-floor DT overlay: [hardware/overlays/yoga-83qr-bwmon-max-floor.dtso](../../hardware/overlays/yoga-83qr-bwmon-max-floor.dtso)
- DTB BWMON invariant audit: [scripts/ram-bwmon-audit.py](../../scripts/ram-bwmon-audit.py)

## Hardware boundary: XBL/AOP LPDDR5X JEDEC frequency lock

On Snapdragon X2 Elite (`qcom,mahua`, Lenovo Yoga Slim 7x Gen 11 / `83QR`), pre-OS firmware (**XBL / TZ / AOP**) performs LPDDR5X PHY training, sets JEDEC timings, and constructs the discrete DDR/LLCC/NoC corner table before UEFI boots Linux:

- **What Linux controls:** With `CONFIG_QCOM_ICC_BWMON=y`, `drivers/soc/qcom/icc-bwmon.c` binds `bwmon_cluster0` (`pmu@100c400`, `GIC_SPI 903`) and `bwmon_cluster1` (`pmu@100d400`, `GIC_SPI 901`) via `"qcom,sdm845-bwmon"`. (`bwmon_cluster2` is deleted in `mahua.dtsi` for the 12-core SKU.) On bandwidth threshold interrupts, the driver votes `opp-peak-kBps` (`800000` to `21332000` kB/s in `cpu_bwmon_opp_table`) across `&hsc_noc MASTER_APPSS_PROC` -> `&mc_virt SLAVE_EBI1` (`QCOM_ICC_TAG_ACTIVE_ONLY`) to `&apps_bcm_voter` over RPMh.
- **What Linux cannot change:** Linux has no direct LPDDR5X PLL, PHY, or JEDEC timing registers. AOP maps aggregated RPMh bandwidth votes onto its pre-trained corners and hard-caps at XBL's trained `Fmax`. Neither `sgl-mem-tune` nor the DT overlays overclock DRAM past XBL's JEDEC ceiling.
- **Upstream DT topology facts:** Neither `glymur.dtsi` nor `mahua.dtsi` defines a `qcom,*-llcc-bwmon` node (only `system-cache-controller@21800000`), and `icc-bwmon.c` votes directly via the OPP/interconnect core without creating `/sys/class/devfreq/*` devices. `sgl-mem-tune` therefore configures devfreq governors only if memory/interconnect devfreq nodes are exposed by the running kernel.

## `sgl-mem-tune` usage

```sh
# Inspect current BWMON DT/driver status, devfreq, ZRAM, THP, MGLRU, and VM sysctls
sgl-mem-tune --profile status

# Preview or apply the daily workstation profile (ZRAM zstd 25%, THP madvise, balanced VM)
sgl-mem-tune --profile balanced --dry-run
sudo sgl-mem-tune --profile balanced

# Preview or apply the high-throughput profile (ZRAM lz4 25%, THP always, performance devfreq if exposed)
sudo sgl-mem-tune --profile max-bw

# Restore pre-tuning VM/THP/devfreq state and reset zram0
sudo sgl-mem-tune --profile revert
```

## `sgl-mem-bench` usage

`sgl-mem-bench` is a zero-dependency benchmark (Python 3 stdlib, auto-compiling an embedded C99+`pthread` shared library when `cc`/`gcc`/`clang` is installed, with a pure-Python + `libc.memcpy` fallback when no compiler is present).

```sh
# Auto engine (uses C99+pthread if cc/gcc is present, else python-stdlib + libc.memcpy)
sgl-mem-bench --output /tmp/bench.json

# Force pure-Python fallback or compact JSON output
sgl-mem-bench --engine python --size-mb 4 --iterations 3 --compact
```

## Verification status

- **Verified in build/sandbox environment:**
  - `hardware/overlays/yoga-83qr-bwmon-perf.dtso` and `hardware/overlays/yoga-83qr-bwmon-max-floor.dtso` compile cleanly with `cpp-13` + `dtc`, apply cleanly onto the adapted v7.4 Mahua base DTB via `fdtoverlay`, and pass `scripts/ram-bwmon-audit.py` and `verify_branch.py`.
  - `host/tuning/sgl-mem-tune` passes `sh -n` / `bash -n` and `--dry-run` / mock-sysfs profile state transitions (`balanced`, `max-bw`, `revert`, `status`).
  - `host/bench/sgl-mem-bench` passes `py_compile` and JSON schema execution on the WSL host (`python-stdlib` + `libc.memcpy` path; `cc`/`gcc` is not installed in this WSL sandbox).
- **Not yet verified on physical hardware:**
  - Live `icc-bwmon` IRQ probing, RPMh DDR/LLCC/NoC corner transitions, ZRAM throughput, and before/after `sgl-mem-bench` LPDDR5X bandwidth/latency numbers on the physical Lenovo Yoga Slim 7x Gen 11 (`83QR`) remain unverified until booted on the target board with a kernel built from `kernel/ram-bwmon.txt`.
