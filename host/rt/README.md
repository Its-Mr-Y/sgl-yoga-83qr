# Real-time partitioning and jitter tools (`host/rt`)

Runtime helpers for Space ROS, cFS, and F Prime flight-software workloads on the Lenovo Yoga Slim 7x Gen 11 (83QR, Qualcomm X2E-80-100 Mahua).

## Mahua 2x6 Cluster Partition

| Cluster | Linux CPUs | Core IP / Capacity | Shared L2 / Perf | Role |
| --- | --- | --- | --- | --- |
| Cluster 0 | `0-5` | `qcom,oryon-2-2` (`1024` DMIPS/MHz) | `&l2_0`, `<&scmi_perf 0>` | OS housekeeping, systemd, non-RT IRQs |
| Cluster 1 | `6-11` | `qcom,oryon-2-1` (`1372` DMIPS/MHz) | `&l2_1`, `<&scmi_perf 1>` | Isolated real-time flight-software loops |

These runtime tools complement the `spaceros-rt` kernel fragment (`kernel/spaceros-rt.txt`, `meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-spaceros-rt.cfg`), the RT device-tree overlay (`hardware/overlays/yoga-83qr-spaceros-rt.dtso`), and the recommended boot cmdline:

```text
isolcpus=nohz,domain,managed_irq,6-11 nohz_full=6-11 rcu_nocbs=6-11 irqaffinity=0-5 preempt=full threadirqs
```

## Files

| File | Suggested install target | Purpose |
| --- | --- | --- |
| `sgl-rt-partition` | `/usr/local/sbin/sgl-rt-partition` (`0755`) | Inspect RT isolation (`--status`), steer mutable IRQs to Cluster 0 (`0-5`), and launch Space ROS / flight software pinned to Cluster 1 (`6-11`) via `taskset` + `chrt` |
| `sgl-rt-jitter-check.py` | `/usr/local/bin/sgl-rt-jitter-check.py` (`0755`) | Pure-Python `cyclictest`-style `CLOCK_MONOTONIC` wake-up jitter probe outputting `p50_us` / `p99_us` / `max_us` JSON |

## Usage

### Inspect current partition and IRQ affinity

```sh
./host/rt/sgl-rt-partition --status
```

### Preview or apply Cluster 0 IRQ steering

```sh
# Dry run (no writes to /proc/irq or sysfs)
./host/rt/sgl-rt-partition --dry-run --steer-irqs

# Steer default_smp_affinity (0x03f) and mutable IRQs to CPUs 0-5 (requires root)
sudo ./host/rt/sgl-rt-partition --steer-irqs --governor performance
```

Note: per-CPU and managed kernel interrupts (such as ARM arch timers and IPIs) cannot be migrated and are counted as `skipped_fixed` without failing the run.

### Launch Space ROS / flight software on Cluster 1

```sh
# Dry run of Cluster 1 FIFO-80 launch
./host/rt/sgl-rt-partition --dry-run -- ros2 run my_fsw_pkg flight_controller

# Live launch (requires CAP_SYS_NICE or sufficient RLIMIT_RTPRIO for chrt -f 80)
./host/rt/sgl-rt-partition -- ros2 run my_fsw_pkg flight_controller
```

### Measure monotonic timer wake-up jitter (JSON)

```sh
# Unpinned baseline (1000 samples at 1000 us = 1 kHz)
python3 ./host/rt/sgl-rt-jitter-check.py --samples 1000 --interval-us 1000

# Isolated Cluster 1 probe under SCHED_FIFO 80 with mlockall
sudo ./host/rt/sgl-rt-partition -- python3 ./host/rt/sgl-rt-jitter-check.py \
    --cpus 6-11 --prio 80 --mlock --require-rt --duration-s 10
```

`sgl-rt-jitter-check.py` uses `libc` `clock_nanosleep(..., TIMER_ABSTIME, ...)` when available (falling back to relative `time.sleep` otherwise) and reports `min_us`, `p50_us`, `p95_us`, `p99_us`, `max_us`, `mean_us`, `overruns`, and `passed` in JSON.

## Verification status

- **Verified locally (host/WSL static and synthetic tests):** POSIX `sh -n` syntax check, Python syntax/AST check, `sgl-rt-partition --status` and `--dry-run` / `--steer-irqs` against synthetic `/proc/irq` and `/sys/devices/system/cpu` fixtures, and `sgl-rt-jitter-check.py` JSON output & percentile logic.
- **Not verified on physical hardware:** Live IRQ migration across Qualcomm X2E-80-100 Mahua GICv3 interrupts, `scmi_perf` frequency governor transitions, and real-time latency bounds on a booted Lenovo Yoga Slim 7x Gen 11 (83QR) remain untested on physical silicon.
