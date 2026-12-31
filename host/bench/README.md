# Hardware telemetry and benchmark suite (`sgl-hw-bench`)

Zero-external-dependency Python 3 stdlib telemetry collector, microbenchmark runner, and report verifier for the Lenovo Yoga Slim 7x Gen 11 (83QR, Snapdragon X2 Elite X2E-80-100, 12-core Mahua).

| File | Installed as | Purpose |
| --- | --- | --- |
| `sgl-hw-bench` | `/usr/local/bin/sgl-hw-bench` (755) | Read-only hardware telemetry, sanitized JSON export, diff, and verify |

Requires Python 3.12+ stdlib only (compatible with SGL rootfs or `/opt/alpine` `python3` via `sgl-alpine`).

## Safety invariants and sanitization

Before sampling telemetry or running benchmarks, `sgl-hw-bench` enforces read-only hardware guards (unless `--allow-non-83qr` is passed for off-target testing):

1. **Board and 12-core Mahua topology:** Verifies `/proc/device-tree/compatible` (or `/sys/firmware/devicetree/base/compatible`) equals `["lenovo,yoga-slim7x-gen11", "qcom,mahua"]`, `/sys/devices/system/cpu/online` is `0-11`, and no cluster2 DT artifacts (`/cpus/cpu@20000..20500`, `/cpus/cpu-map/cluster2`, `/soc@0/pmu@100e400`) exist.
2. **TLMM GPIO 65 EC reset reservation:** Verifies `/soc@0/pinctrl@f100000/gpio-reserved-ranges` equals `(4, 4, 10, 2, 44, 4, 65, 1)` so GPIO 65 (`<65 1>`) stays reserved. Never opens `/dev/gpiochip*` or `/sys/class/gpio/*`.
3. **Thermal critical trip ceiling:** Verifies no `thermal_zone*` `critical` trip point exceeds `115000` mC (115 °C).
4. **Read-only block policy:** Never opens `/dev/nvme*` with write flags and never modifies partition tables or `ro` state. Sequential NVMe read benchmarking requires `--nvme-raw` and opens strictly with `O_RDONLY` (`O_DIRECT` when supported by the target).
5. **PII / secret stripping (`AGENTS.md`):** Uses an allowlist of safe telemetry files (never reads `serial_number`, `product_serial`, `product_uuid`, `wwid`, `nguid`, `eui`, `machine-id`, MAC `address`, `PARTUUID`, or `UUID`) and runs a recursive sanitizer stripping forbidden keys plus MACs, UUIDs, home usernames, and local hostnames before writing JSON.

## Usage

### Modes

```sh
# Fast telemetry snapshot (default 2s window, skips memory/NVMe stress)
sgl-hw-bench --mode quick --out report-quick.json

# Power & RPMH sleep residency focus (default 10s window, quiet sampling)
sgl-hw-bench --mode battery --window 15 --out report-battery.json

# Full telemetry + cluster0/1 compute + LLCC/DDR bandwidth + optional O_RDONLY NVMe read
sgl-hw-bench --mode perf --nvme-raw --out report-perf.json

# Offline synthetic 83QR Mahua fixture (no physical hardware required)
sgl-hw-bench --mode mock --json
```

### Subcommands

- `sgl-hw-bench collect [--mode quick|battery|perf|mock] [--profile baseline|battery|performance] [--window SECS] [--nvme-raw] [--skip-mem] [--allow-non-83qr] [--json] [--out FILE]`
- `sgl-hw-bench diff BASE.json TARGET.json [--json] [--strict]` — compares battery power, RPMH sleep residency, thermal peaks, LLCC/DDR bandwidth, cluster0/1 compute throughput, NVMe read speed, USB-C ports, and audio cards (`--strict` exits 1 on >= 5% regressions).
- `sgl-hw-bench verify REPORT.json [--json]` — validates `sgl-hw-bench/v1` schema, Mahua safety invariants, and zero-PII compliance.

## Telemetry sources queried

| Domain | Linux sysfs / procfs / debugfs / DT paths |
| --- | --- |
| Identity & GPIO guard | `/proc/device-tree/{compatible,model,cpus,soc@0/pinctrl@f100000/gpio-reserved-ranges}`, `/sys/devices/system/cpu/online`, `/sys/class/dmi/id/product_name` |
| Battery & power | `/sys/class/power_supply/qcom-battmgr-bat` (`status`, `capacity`, `power_now`, `voltage_now`, `current_now`, `energy_now`, `energy_full`, `energy_full_design`, `temp`, `cycle_count`) and sibling supplies |
| RPMH sleep & idle | `/sys/kernel/debug/qcom_sleep_stats/*`, `/sys/power/rpmh_stats/*`, `/sys/power/system_sleep/*`, `/sys/devices/system/cpu/cpu*/cpuidle/state*` |
| CPU clocks & utilization | `/sys/devices/system/cpu/cpufreq/policy*`, `/proc/stat` |
| Thermals | `/sys/class/thermal/thermal_zone*` (`type`, `temp`, `trip_point_*`), `/sys/class/hwmon/hwmon*` |
| Memory & DDR/LLCC bwmon | `/proc/meminfo`, `/sys/class/devfreq/*`, plus C-backed `bytearray` copy and `zlib.crc32` working-set benchmarks (4 MiB LLCC / 64 MiB DDR in `perf` mode) |
| NVMe | `/sys/class/nvme/nvme*` (`model`, `firmware_rev`, `state`, `transport`, PCIe link speed/width), `/sys/block/nvme*n*` (`ro`, `size`, `queue/*`, `PARTNAME`), optional `O_RDONLY | O_DIRECT` read benchmark |
| USB-C & audio | `/sys/class/typec/port*`, `/sys/class/udc/*`, `/sys/bus/usb/devices/*` (VID/PID/speed only), `/sys/class/sound/card*`, `/proc/asound/cards` |

## Verification status

- **Tested in this branch:**
  - `python3 -m py_compile host/bench/sgl-hw-bench`
  - `sgl-hw-bench --mode mock --json`, `collect --mode mock`, `verify`, and `diff --strict` end-to-end against the built-in synthetic 83QR Mahua fixture.
  - Adversarial fixture checks verifying exit-1 failures when TLMM GPIO 65 reservation is altered, thermal critical trip exceeds `115000` mC, cluster2 CPUs (`0-17`) are exposed, or PII keys/MACs/UUIDs are injected.
  - `sgl-hw-bench --allow-non-83qr --mode quick --window 0.2 --json` on WSL2 Ubuntu (verifying graceful fallback when DT, `qcom-battmgr-bat`, and root-only `debugfs` are absent).
- **Not tested:** Execution on physical Lenovo Yoga Slim 7x Gen 11 (83QR) hardware (live `qcom-battmgr-bat` draw, live `qcom_sleep_stats` residency, live Oryon cluster0/1 scaling, live LPDDR5x/LLCC bandwidth, live PCIe5 NVMe `O_DIRECT` throughput, and live UCSI/audio sysfs).
