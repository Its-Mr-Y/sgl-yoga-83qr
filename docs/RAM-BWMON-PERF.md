# Memory Bandwidth Unlock & LPDDR5X BWMON Performance Tuning (`feat/perf-ram-bwmon-dcvs`)

Technical reference for enabling Qualcomm CPU-to-DDR bandwidth scaling (`CONFIG_QCOM_ICC_BWMON`), Device Tree BWMON overlays, ZRAM/THP/MGLRU virtual-memory tuning, and reproducible memory benchmarking on Space Grade Linux for the **Lenovo Yoga Slim 7x Gen 11 (`83QR`, Snapdragon X2 Elite `X2E-80-100` Mahua, 32 GiB LPDDR5X)**.

---

## 1. The Honest Hardware Boundary: XBL/AOP LPDDR5X Lock vs. BWMON Starvation

### What Linux Cannot Change (XBL / TZ / AOP Boundary)

- **Pre-OS DRAM training:** Before UEFI hands control to `SGL.EFI`, Qualcomm firmware (**XBL / TZ / AOP**) executes LPDDR5X PHY training, sets JEDEC timings, and constructs the discrete DDR / LLCC / NoC operating-point corner table.
- **No Linux DRAM PLL or timing registers:** Linux has no direct register interface to LPDDR5X PLL multipliers, PHY calibration, or JEDEC timings (`tCL`/`tRCD`/`tRP`/`tRFC`).
- **RPMh BCM voting ceiling:** In [glymur.dtsi](../../../upstream-ref/v7.4/arch/arm64/boot/dts/qcom/glymur.dtsi), `apps_bcm_voter` (`compatible = "qcom,bcm-voter"` inside `apps_rsc: rsc@18900000`, `qcom,tcs-config = <ACTIVE_TCS 2>, <SLEEP_TCS 3>, <WAKE_TCS 3>, <CONTROL_TCS 0>`) submits interconnect bandwidth votes to AOP over RPMh. AOP aggregates all subsystem votes, maps them onto its pre-trained discrete corners, and **hard-caps at XBL's trained `Fmax`**.
- **Bottom line:** Neither kernel configs, DT overlays, nor `sgl-mem-tune` can overclock LPDDR5X beyond XBL's trained JEDEC ceiling.

### Why Baseline SGL Starves Memory Bandwidth Today

- **Missing BWMON driver in baseline configs:** [kernel/yoga83qr.cfg](../kernel/yoga83qr.cfg) and [kernel/hardware.txt](../kernel/hardware.txt) already enable `CONFIG_INTERCONNECT=y`, `CONFIG_INTERCONNECT_QCOM=y`, `CONFIG_INTERCONNECT_QCOM_GLYMUR=y`, `CONFIG_QCOM_RPMH=y`, and `CONFIG_QCOM_LLCC=y`, **but omit `CONFIG_QCOM_ICC_BWMON` and `CONFIG_PM_DEVFREQ`**.
- **Zero dynamic CPU bandwidth votes:** Without `CONFIG_QCOM_ICC_BWMON=y`, the Mahua CPU cluster bandwidth monitors never probe in Linux. The CPU-to-DRAM interconnect path (`<&hsc_noc MASTER_APPSS_PROC QCOM_ICC_TAG_ACTIVE_ONLY &mc_virt SLAVE_EBI1 QCOM_ICC_TAG_ACTIVE_ONLY>`) casts **no** dynamic bandwidth votes, leaving DDR/LLCC/NoC stuck at boot/peripheral-only floor corners during CPU memory-bound workloads.

Unlocking `CONFIG_QCOM_ICC_BWMON=y` restores Qualcomm's intended hardware-monitored dynamic clock/voltage scaling (DCVS) up to XBL's trained JEDEC top speed.

---

## 2. Upstream Mahua/Glymur DT Topology & `icc-bwmon.c` Mechanics

### CPU BWMON Nodes on 12-Core Mahua (`X2E-80-100`)

In Linux `v7.4` (`glymur.dtsi` and `mahua.dtsi`):

| DT Label & Node | MMIO `reg` | Interrupt | Interconnect Path | Mahua Status |
| --- | --- | --- | --- | --- |
| `bwmon_cluster0: pmu@100c400` | `0x0100c400` (`0x600`) | `GIC_SPI 903` (`LEVEL_HIGH`) | `hsc_noc MASTER_APPSS_PROC` -> `mc_virt SLAVE_EBI1` (`QCOM_ICC_TAG_ACTIVE_ONLY`) | Active (6 cores) |
| `bwmon_cluster1: pmu@100d400` | `0x0100d400` (`0x600`) | `GIC_SPI 901` (`LEVEL_HIGH`) | `hsc_noc MASTER_APPSS_PROC` -> `mc_virt SLAVE_EBI1` (`QCOM_ICC_TAG_ACTIVE_ONLY`) | Active (6 cores) |
| `bwmon_cluster2: pmu@100e400` | `0x0100e400` (`0x600`) | `GIC_SPI 902` (`LEVEL_HIGH`) | Same | **Deleted** by `/delete-node/ &bwmon_cluster2;` in `mahua.dtsi` |

- **No separate `llcc-bwmon` DT node:** Unlike older Snapdragon SoCs (e.g. `hamoa` / `sc7280`), neither `glymur.dtsi` nor `mahua.dtsi` defines a `qcom,*-llcc-bwmon` node. `system-cache-controller@21800000` (`compatible = "qcom,glymur-llcc"`) defines only the 12 LLCC slice register regions (`llcc0_base..llcc11_base`), broadcast bases (`llcc_broadcast_base`, `llcc_broadcast_and_base`), and `GIC_SPI 266`. CPU BWMONs vote end-to-end across `MASTER_APPSS_PROC -> SLAVE_EBI1`.

### Driver Binding & Hardware Sampling State Machine (`drivers/soc/qcom/icc-bwmon.c`)

1. **Compatible fallback:** `bwmon_cluster0` and `bwmon_cluster1` declare `compatible = "qcom,glymur-cpu-bwmon", "qcom,sdm845-bwmon"`. Upstream `bwmon_of_match` matches `"qcom,sdm845-bwmon"` -> `sdm845_cpu_bwmon_data`:
   - `sample_ms = 4`: 4 ms hardware sampling window (`F_SAMPLE_WINDOW = mult_frac(4, 19200000, 1000) = 76800` ticks of `HW_TIMER_HZ = 19200000` Hz).
   - `count_unit_kb = 64`: 64 KiB per counter tick.
   - `zone1_thres_count = 3`: 3 consecutive Zone 1 hits required before stepping down.
   - `zone3_thres_count = 1`: 1 Zone 3 hit triggers immediate step-up IRQ.
   - `quirks = BWMON_HAS_GLOBAL_IRQ`: unified register space with `-0x100` global IRQ offset (`0x08` clear, `0x0c` enable).
2. **12-bit hardware threshold math:** `F_THRESHOLD_LOW`, `F_THRESHOLD_MED`, and `F_THRESHOLD_HIGH` are 12-bit fields (`0..4095`). In `bwmon_set_threshold()`:
   - `thres = ((opp-peak-kBps / 64) * 4) / 1000`
   - Any active `opp-peak-kBps` must satisfy `1 <= thres <= 4095` (enforced by [scripts/ram-bwmon-audit.py](../scripts/ram-bwmon-audit.py)).
3. **Direct OPP voting (not `devfreq`):** On Zone 1/Zone 3 interrupts, `bwmon_intr_thread()` resolves `target_opp` via `dev_pm_opp_find_bw_ceil()`/`floor()` and calls `dev_pm_opp_set_opp()`, issuing `opp-peak-kBps` interconnect votes directly without registering a `/sys/class/devfreq/*` device.

### Upstream `cpu_bwmon_opp_table` & Overlay Comparison

| OPP Node | `opp-peak-kBps` (kB/s) | Equivalent GB/s (decimal) | 12-bit HW Threshold | `bwmon-perf` Overlay | `bwmon-max-floor` Overlay |
| --- | ---: | ---: | ---: | --- | --- |
| `opp-0` | `800000` | `0.80` | `50` | Active (floor) | `status = "disabled"` |
| `opp-1` | `2188800` | `2.19` | `136` | Active | `status = "disabled"` |
| `opp-2` | `5414400` | `5.41` | `338` | Active | `status = "disabled"` |
| `opp-3` | `6220800` | `6.22` | `388` | Active | **Active (new floor)** |
| `opp-4` | `6835200` | `6.84` | `427` | Active | Active |
| `opp-5` | `8371200` | `8.37` | `523` | Active | Active |
| `opp-6` | `10944000` | `10.94` | `684` | Active | Active |
| `opp-7` | `12748800` | `12.75` | `796` | Active | Active |
| `opp-8` | `14745600` | `14.75` | `921` | Active | Active |
| `opp-9` | `16896000` | `16.90` | `1056` | Active | Active |
| `opp-10` | `19046400` | `19.05` | `1190` | Active | Active |
| `opp-11` | `21332000` | `21.33` | `1333` | **Active (ceiling)** | **Active (ceiling)** |

---

## 3. Branch Deliverables

### Kernel Configuration & Kas Profile

- [kernel/ram-bwmon.txt](../kernel/ram-bwmon.txt): Symbol list (`INTERCONNECT_QCOM_GLYMUR`, `QCOM_LLCC`, `QCOM_ICC_BWMON`, `PM_DEVFREQ`, `DEVFREQ_GOV_SIMPLE_ONDEMAND`, `DEVFREQ_GOV_PERFORMANCE`, `DEVFREQ_GOV_USERSPACE`, `ZRAM`, `ZRAM_BACKEND_LZ4`, `ZRAM_BACKEND_ZSTD`, `CRYPTO_LZ4`, `CRYPTO_ZSTD`, `TRANSPARENT_HUGEPAGE`, `LRU_GEN`, `LRU_GEN_ENABLED`).
- [meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-ram-bwmon.cfg](../meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-ram-bwmon.cfg): Non-modular (`# CONFIG_MODULES is not set`, all `=y`) Linux `v7.4` fragment including prerequisites (`CONFIG_PM`, `CONFIG_PM_OPP`, `CONFIG_REGMAP`, `CONFIG_REGMAP_MMIO`, `CONFIG_SWAP`, `CONFIG_ZSMALLOC`, `CONFIG_CRYPTO`).
- [kas/yoga-83qr-ram-bwmon.yml](../kas/yoga-83qr-ram-bwmon.yml): Composable Kas overlay retaining `PREFERRED_PROVIDER_virtual/kernel = "linux-dummy"` (SGL builds the `v7.4` kernel externally) and recording the paired fragment, default `perf` DT overlay, and ZRAM defaults (`lz4`, `8192` MiB).

### Device Tree Overlays & Invariant Audit

The pinned reference board [hardware/glymur-lenovo-yoga-slim7x.dts](../hardware/glymur-lenovo-yoga-slim7x.dts) is untouched (SHA-256 preserved). Both overlays target the Mahua-adapted base DTB via `fdtoverlay`:

1. **[hardware/overlays/yoga-83qr-bwmon-perf.dtso](../hardware/overlays/yoga-83qr-bwmon-perf.dtso)** (recommended default):
   - Explicitly sets `status = "okay"` and the validated `MASTER_APPSS_PROC -> SLAVE_EBI1` interconnect + `&cpu_bwmon_opp_table` bindings on `&bwmon_cluster0` and `&bwmon_cluster1`, keeping all 12 Qualcomm OPPs (`800000..21332000` kB/s).
2. **[hardware/overlays/yoga-83qr-bwmon-max-floor.dtso](../hardware/overlays/yoga-83qr-bwmon-max-floor.dtso)** (**EXPERIMENTAL — higher idle power**):
   - Disables `opp-0` (`800000`), `opp-1` (`2188800`), and `opp-2` (`5414400`) via `status = "disabled"`.
   - Because Linux's OPP core (`of.c`) skips disabled child nodes, `icc-bwmon.c` probes with `min_bw_kbps = 6220800` (`opp-3`) and `max_bw_kbps = 21332000` (`opp-11`), preventing DDR/LLCC/NoC votes from dropping below 6.22 GB/s between bursts at the cost of higher idle SoC/DRAM power draw.
3. **[scripts/ram-bwmon-audit.py](../scripts/ram-bwmon-audit.py)**:
   - Parses compiled `.dtb` binaries without external `libfdt`, verifies `qcom,mahua` compatibility, `bwmon_cluster0` (`0x0100c400`) + `bwmon_cluster1` (`0x0100d400`), absence of `bwmon_cluster2` (`0x0100e400`), strictly monotonic unique active `opp-peak-kBps` entries, 12-bit hardware threshold bounds (`1..4095`), configurable `--min-floor-kbps` / `--min-ceiling-kbps` / `--max-ceiling-kbps`, and optional `--strict-yoga` (runs full [scripts/audit-v12.py](../scripts/audit-v12.py) 12-CPU + EC-reset GPIO 65 + shared-GENI checks).

### Userspace VM, ZRAM, THP & MGLRU Tuning

- **[host/tuning/90-sgl-vm-perf.conf](../host/tuning/90-sgl-vm-perf.conf)** (`/etc/sysctl.d/90-sgl-vm-perf.conf`):
  - `vm.swappiness = 100` & `vm.page-cluster = 0`: appropriate for in-memory compressed ZRAM swap (no rotational seek cost; 8-page readahead wastes CPU decompression cycles).
  - `vm.watermark_boost_factor = 0` & `vm.watermark_scale_factor = 125`: avoids kswapd over-reclaim spikes while preserving ~1.25% zone headroom against direct-reclaim stalls on 32 GiB RAM.
  - `vm.dirty_background_ratio = 5` & `vm.dirty_ratio = 15`: bounds dirty page accumulation to smooth NVMe writeback.
  - `vm.vfs_cache_pressure = 50`, `vm.min_free_kbytes = 131072` (128 MiB atomic/DMA/PCIe/Wi-Fi headroom), `vm.compaction_proactiveness = 20`.
- **[host/tuning/sgl-mem-tune](../host/tuning/sgl-mem-tune)** (`/usr/local/bin/sgl-mem-tune`):
  - Profiles: `status` (read-only diagnostics), `balanced` (ZRAM `zstd` 25%, THP `madvise`/`defer+madvise`, balanced VM sysctls), `max-bw` (ZRAM `lz4` 25%, THP `always`/`madvise`, `vm.swappiness=60`, `vm.watermark_scale_factor=200`, `vm.min_free_kbytes=262144`, `vm.compaction_proactiveness=30`, `performance` devfreq if exposed), and `revert` (restores saved pre-tuning values from `/var/lib/sgl-mem-tune/saved.env` and resets `zram0`).
  - Supports `--dry-run` and `SGL_MEM_SYSFS`/`SGL_MEM_PROCFS`/`SGL_MEM_DEV`/`SGL_MEM_STATE_DIR` overrides for offline testing. See [host/tuning/README.md](../host/tuning/README.md) for usage examples.

### Reproducible Memory Benchmark

- **[host/bench/sgl-mem-bench](../host/bench/sgl-mem-bench)** (`/usr/local/bin/sgl-mem-bench`):
  - **Zero external dependencies:** Uses Python 3 stdlib, auto-compiling an embedded C99 + `pthread` shared library (`-O3 -std=c99 -fPIC -shared -pthread`) when `cc`/`gcc`/`clang` is present for true hardware STREAM (`copy`, `scale`, `add`, `triad`) and cache-defeating Sattolo single-cycle pointer-chase latency (`ns/hop`).
  - **Pure-Python + `libc.memcpy` fallback:** When no C compiler is installed on SGL, `--engine auto` selects `python-stdlib` (native `libc.memcpy` multi-thread `copy_libc` plus CPython `array('d')`/`array('I')` loop kernels, explicitly flagged in `warnings` so interpreter overhead is never misreported as DRAM hardware bandwidth).
  - Emits schema-v1 JSON with live telemetry (`bwmon_dt`, `icc_bwmon_bound`, `devfreq`, `zram`, `thp`, `vm` sysctls, `lru_gen_enabled`).

---

## 4. Verification Status: What Is Verified vs. Unverified

### Verified in Build & Test Environment

| Component | Verification Performed | Outcome |
| --- | --- | --- |
| Reference board SHA-256 | `verify_branch.py` checks [hardware/glymur-lenovo-yoga-slim7x.dts](../hardware/glymur-lenovo-yoga-slim7x.dts) against pinned SHA-256 | Pass (unmodified) |
| Both `.dtso` overlays | Preprocessed (`cpp-13`), compiled (`dtc -@`), merged onto `mahua.py`-adapted `v7.4` base DTB (`fdtoverlay`), audited by `audit-v12.py` + `ram-bwmon-audit.py --strict-yoga` | Pass (`perf`: 12 active OPPs `800000..21332000`; `max-floor`: 9 active OPPs `6220800..21332000`, 3 disabled; 12 CPUs and EC-reset GPIO 65 intact) |
| `scripts/ram-bwmon-audit.py` | Unit tests in [tests/test_ram_bwmon.py](../tests/test_ram_bwmon.py) over synthetic valid/invalid FDTs and merged real Mahua DTBs | Pass |
| `host/tuning/sgl-mem-tune` & `90-sgl-vm-perf.conf` | `sh -n`, `bash -n`, `--dry-run`, `status`, and live `max-bw`/`balanced`/`revert` transitions on mock sysfs/procfs/devfreq | Pass |
| `host/bench/sgl-mem-bench` | `py_compile`, `--engine python` JSON + `--text` + `--compact` quick runs, schema validation | Pass |
| Full repo test suite | `python3 -m unittest discover -s tests` and `verify_branch.py` | Pass |

### Not Yet Verified (Requires Kernel Rebuild & Physical Yoga 83QR Hardware)

1. **Linux `v7.4` kernel compilation (`make olddefconfig` + `Image`):** The kernel tarball was not compiled in this branch; `Kconfig` symbol resolution of `yoga-83qr-ram-bwmon.cfg` against `linux-7.4` (`scripts/hw-kernel.py` / external Yocto kernel build) must be verified during the next kernel build.
2. **Live `icc-bwmon` probe & RPMh voting on `X2E-80-100`:** Binding `qcom-bwmon` to `pmu@100c400` and `pmu@100d400`, Zone 1/Zone 3 interrupt transitions, and `trace_qcom_bwmon_update` traces have not yet been observed on physical Yoga `83QR` silicon.
3. **Physical LPDDR5X bandwidth, latency, ZRAM, and idle power deltas:** Before/after `sgl-mem-bench` (`--engine c`) GB/s and ns/hop numbers, ZRAM `lz4` vs. `zstd` throughput, and the idle battery-drain cost of `yoga-83qr-bwmon-max-floor.dtso` (`6.22 GB/s` floor) remain unmeasured until booted on the target hardware.
