#!/usr/bin/env python3
"""Cyclictest-style pure-Python monotonic timer jitter probe.

Measures wake-up latency against periodic CLOCK_MONOTONIC targets using
clock_nanosleep(TIMER_ABSTIME) when libc exposes it (with a relative
time.sleep fallback), and prints p50/p99/max microsecond statistics as JSON.
"""
import argparse
import ctypes
import ctypes.util
import json
import math
import os
from pathlib import Path
import sys
import time

TIMER_ABSTIME = 1
EINTR = 4
MCL_CURRENT = 1
MCL_FUTURE = 2


class _Timespec(ctypes.Structure):
    _fields_ = [("tv_sec", ctypes.c_long), ("tv_nsec", ctypes.c_long)]


def _load_libc():
    try:
        libc = ctypes.CDLL(None, use_errno=True)
    except OSError:
        return None
    if not hasattr(libc, "clock_nanosleep"):
        return None
    libc.clock_nanosleep.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        ctypes.POINTER(_Timespec),
        ctypes.POINTER(_Timespec),
    ]
    libc.clock_nanosleep.restype = ctypes.c_int
    if hasattr(libc, "mlockall"):
        libc.mlockall.argtypes = [ctypes.c_int]
        libc.mlockall.restype = ctypes.c_int
    return libc


def parse_cpulist(spec: str) -> list[int]:
    """Parse a Linux CPU list such as '6-11' or '6,8,10' into sorted ints."""
    cpus = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"Empty token in CPU list: {spec!r}")
        if "-" in part:
            lo_s, hi_s = part.split("-", 1)
            lo, hi = int(lo_s), int(hi_s)
            if lo < 0 or hi < lo:
                raise ValueError(f"Invalid CPU range: {part!r}")
            cpus.update(range(lo, hi + 1))
        else:
            cpu = int(part)
            if cpu < 0:
                raise ValueError(f"Invalid CPU id: {part!r}")
            cpus.add(cpu)
    return sorted(cpus)


def percentile(sorted_values: list[float], pct: float) -> float:
    """Linear-interpolated percentile on a non-empty sorted list."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = (len(sorted_values) - 1) * (pct / 100.0)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return float(sorted_values[lo])
    frac = pos - lo
    return float(sorted_values[lo] * (1.0 - frac) + sorted_values[hi] * frac)


def summarize_latencies_ns(
    latencies_ns: list[int],
    interval_us: int,
    max_threshold_us: float | None = None,
) -> dict:
    """Compute p50/p99/max summary statistics in microseconds."""
    if not latencies_ns:
        raise ValueError("No samples recorded")
    lat_us = sorted(max(0, ns) / 1000.0 for ns in latencies_ns)
    n = len(lat_us)
    interval_ns = interval_us * 1000
    overruns = sum(1 for ns in latencies_ns if ns >= interval_ns)
    max_us = round(lat_us[-1], 3)
    passed = True if max_threshold_us is None else (lat_us[-1] <= max_threshold_us)
    return {
        "samples": n,
        "min_us": round(lat_us[0], 3),
        "p50_us": round(percentile(lat_us, 50.0), 3),
        "p95_us": round(percentile(lat_us, 95.0), 3),
        "p99_us": round(percentile(lat_us, 99.0), 3),
        "max_us": max_us,
        "mean_us": round(sum(lat_us) / n, 3),
        "overruns": overruns,
        "passed": passed,
    }


def _sleep_until_abstime(libc, clock_id: int, target_ns: int) -> None:
    ts = _Timespec(target_ns // 1_000_000_000, target_ns % 1_000_000_000)
    while True:
        rc = libc.clock_nanosleep(clock_id, TIMER_ABSTIME, ctypes.byref(ts), None)
        if rc == 0:
            return
        if rc == EINTR:
            continue
        raise OSError(rc, os.strerror(rc))


def _sleep_until_relative(clock_id: int, target_ns: int) -> None:
    rem_ns = target_ns - time.clock_gettime_ns(clock_id)
    if rem_ns > 0:
        time.sleep(rem_ns / 1_000_000_000.0)


def run_probe(
    samples: int,
    interval_us: int,
    warmup: int = 10,
    sleep_mode: str = "auto",
) -> tuple[list[int], str]:
    """Run periodic CLOCK_MONOTONIC wake-up loop and return latencies in ns."""
    clock_id = getattr(time, "CLOCK_MONOTONIC", 1)
    libc = _load_libc() if sleep_mode in ("auto", "abstime") else None
    if sleep_mode == "abstime" and libc is None:
        raise RuntimeError("clock_nanosleep(TIMER_ABSTIME) unavailable in libc")

    if libc is not None:
        actual_mode = "clock_nanosleep_abstime"
        wait_fn = lambda target: _sleep_until_abstime(libc, clock_id, target)
    else:
        actual_mode = "time_sleep_relative"
        wait_fn = lambda target: _sleep_until_relative(clock_id, target)

    interval_ns = interval_us * 1000
    total = warmup + samples
    latencies_ns: list[int] = []

    target_ns = time.clock_gettime_ns(clock_id) + interval_ns
    for idx in range(total):
        wait_fn(target_ns)
        now_ns = time.clock_gettime_ns(clock_id)
        lat_ns = now_ns - target_ns
        if idx >= warmup:
            latencies_ns.append(lat_ns)
        # Advance cleanly without bursting multiple missed periods into zeros.
        target_ns += interval_ns
        if target_ns <= now_ns:
            missed = ((now_ns - target_ns) // interval_ns) + 1
            target_ns += missed * interval_ns

    return latencies_ns, actual_mode


def configure_runtime(
    cpus: list[int] | None,
    fifo_prio: int | None,
    mlock: bool,
    require_rt: bool,
) -> tuple[list[int], dict, dict]:
    """Apply optional CPU affinity, SCHED_FIFO, and mlockall."""
    if cpus is not None:
        if not hasattr(os, "sched_setaffinity"):
            raise RuntimeError("os.sched_setaffinity unavailable on this platform")
        os.sched_setaffinity(0, set(cpus))
    active_cpus = sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (cpus or [])

    sched_info: dict = {"policy": "SCHED_OTHER", "priority": 0, "applied": False}
    if fifo_prio is not None:
        sched_info["policy"] = "SCHED_FIFO"
        sched_info["priority"] = fifo_prio
        try:
            if not hasattr(os, "sched_setscheduler") or not hasattr(os, "SCHED_FIFO"):
                raise OSError("os.sched_setscheduler/SCHED_FIFO unavailable")
            os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(fifo_prio))
            sched_info["applied"] = True
        except (OSError, PermissionError) as exc:
            sched_info["error"] = str(exc)
            if require_rt:
                raise RuntimeError(f"Failed to set SCHED_FIFO {fifo_prio}: {exc}") from exc
            print(f"warning: could not set SCHED_FIFO {fifo_prio}: {exc}", file=sys.stderr)
    elif hasattr(os, "sched_getscheduler"):
        cur_pol = os.sched_getscheduler(0)
        if cur_pol == getattr(os, "SCHED_FIFO", -1):
            sched_info["policy"] = "SCHED_FIFO"
            sched_info["priority"] = os.sched_getparam(0).sched_priority
            sched_info["applied"] = True
        elif cur_pol == getattr(os, "SCHED_RR", -1):
            sched_info["policy"] = "SCHED_RR"
            sched_info["priority"] = os.sched_getparam(0).sched_priority
            sched_info["applied"] = True

    mlock_info: dict = {"requested": mlock, "applied": False}
    if mlock:
        libc = _load_libc()
        if libc is not None and hasattr(libc, "mlockall"):
            rc = libc.mlockall(MCL_CURRENT | MCL_FUTURE)
            if rc == 0:
                mlock_info["applied"] = True
            else:
                err = ctypes.get_errno()
                msg = os.strerror(err)
                mlock_info["error"] = msg
                if require_rt:
                    raise RuntimeError(f"mlockall failed: {msg}")
                print(f"warning: mlockall failed: {msg}", file=sys.stderr)
        else:
            mlock_info["error"] = "mlockall unavailable"
            if require_rt:
                raise RuntimeError("mlockall unavailable")

    return active_cpus, sched_info, mlock_info


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Pure-Python cyclictest-style monotonic timer jitter probe (JSON output)."
    )
    p.add_argument(
        "--interval-us",
        type=int,
        default=1000,
        help="Timer period in microseconds (default: 1000 = 1 kHz)",
    )
    p.add_argument(
        "--samples",
        type=int,
        default=1000,
        help="Number of measured wakeups after warmup (default: 1000)",
    )
    p.add_argument(
        "--duration-s",
        type=float,
        default=None,
        help="Measurement duration in seconds (overrides --samples when set)",
    )
    p.add_argument(
        "--warmup",
        type=int,
        default=10,
        help="Warmup wakeups discarded before recording (default: 10)",
    )
    p.add_argument(
        "--cpus",
        type=str,
        default=None,
        help="Optional CPU affinity list, e.g. '6' or '6-11'",
    )
    p.add_argument(
        "--prio",
        type=int,
        default=None,
        help="Optional SCHED_FIFO priority (1-99)",
    )
    p.add_argument(
        "--mlock",
        action="store_true",
        help="Lock process memory with mlockall(MCL_CURRENT | MCL_FUTURE)",
    )
    p.add_argument(
        "--require-rt",
        action="store_true",
        help="Fail instead of warning if SCHED_FIFO or mlockall cannot be applied",
    )
    p.add_argument(
        "--max-threshold-us",
        type=float,
        default=None,
        help="Optional maximum latency threshold in us (exit 1 if max_us exceeds it)",
    )
    p.add_argument(
        "--sleep-mode",
        choices=("auto", "abstime", "relative"),
        default="auto",
        help="Timer wait backend (default: auto -> clock_nanosleep TIMER_ABSTIME)",
    )
    p.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to also write the JSON report",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.interval_us <= 0:
        print("error: --interval-us must be > 0", file=sys.stderr)
        return 2
    if args.warmup < 0:
        print("error: --warmup must be >= 0", file=sys.stderr)
        return 2
    if args.prio is not None and not (1 <= args.prio <= 99):
        print("error: --prio must be in 1..99", file=sys.stderr)
        return 2
    if args.max_threshold_us is not None and (
        not math.isfinite(args.max_threshold_us) or args.max_threshold_us <= 0
    ):
        print("error: --max-threshold-us must be finite and > 0", file=sys.stderr)
        return 2

    samples = args.samples
    if args.duration_s is not None:
        if args.duration_s <= 0:
            print("error: --duration-s must be > 0", file=sys.stderr)
            return 2
        samples = max(1, int(round((args.duration_s * 1_000_000.0) / args.interval_us)))
    elif samples <= 0:
        print("error: --samples must be > 0", file=sys.stderr)
        return 2

    cpus = parse_cpulist(args.cpus) if args.cpus is not None else None
    try:
        active_cpus, sched_info, mlock_info = configure_runtime(
            cpus=cpus,
            fifo_prio=args.prio,
            mlock=args.mlock,
            require_rt=args.require_rt,
        )
        latencies_ns, timer_mode = run_probe(
            samples=samples,
            interval_us=args.interval_us,
            warmup=args.warmup,
            sleep_mode=args.sleep_mode,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"sgl-rt-jitter-check: error: {exc}", file=sys.stderr)
        return 1

    stats = summarize_latencies_ns(
        latencies_ns,
        interval_us=args.interval_us,
        max_threshold_us=args.max_threshold_us,
    )
    report = {
        "tool": "sgl-rt-jitter-check",
        "clock": "CLOCK_MONOTONIC",
        "timer_mode": timer_mode,
        "interval_us": args.interval_us,
        "warmup_samples": args.warmup,
        "cpu_affinity": active_cpus,
        "scheduler": sched_info,
        "mlockall": mlock_info,
        **stats,
    }
    if args.max_threshold_us is not None:
        report["max_threshold_us"] = args.max_threshold_us

    payload = json.dumps(report, indent=2) + "\n"
    sys.stdout.write(payload)
    if args.output is not None:
        args.output.write_text(payload, encoding="utf-8")

    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
