#!/usr/bin/env python3
"""
Space Grade Linux — 0RB1T <-> Lenovo Yoga 83QR Live Hardware Telemetry Bridge.

Combines:
  - Live 0RB1T persistent orbital server status (polled via HTTP JSON/status from
    http://127.0.0.1:8080 or https://0rb1t.mr-y.dev, non-blocking with timeout)
  - Yoga 83QR hardware status (active DRM DP/eDP outputs, 12-core Cluster 0/1
    clocks, peak TSENS thermal reading, and battery wattage/SoC)

Zero external dependencies (Python 3 stdlib). Sanitized output (no serials/MACs/UUIDs).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import signal
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def read_text(path: Path, default: str = "") -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return default


def read_int(path: Path, default: int | None = None) -> int | None:
    s = read_text(path)
    try:
        return int(s) if s else default
    except ValueError:
        return default


def probe_drm_displays(sysfs: Path = Path("/sys")) -> list[dict[str, str]]:
    drm = sysfs / "class/drm"
    out = []
    if not drm.is_dir():
        return out
    for entry in sorted(drm.glob("card*-*")):
        st = read_text(entry / "status")
        if st:
            out.append({
                "connector": entry.name,
                "status": st,
                "enabled": read_text(entry / "enabled", "unknown"),
            })
    return out


def probe_hardware_summary(sysfs: Path = Path("/sys")) -> dict[str, Any]:
    c0, c1 = [], []
    for i in range(12):
        khz = read_int(sysfs / f"devices/system/cpu/cpu{i}/cpufreq/scaling_cur_freq")
        if khz is not None:
            (c0 if i < 6 else c1).append(khz / 1000.0)

    temps = []
    tz_root = sysfs / "class/thermal"
    if tz_root.is_dir():
        for tz in tz_root.glob("thermal_zone*"):
            mc = read_int(tz / "temp")
            if mc is not None:
                temps.append(mc / 1000.0)

    bat_pct, bat_w, bat_st = None, None, "Unknown"
    ps_root = sysfs / "class/power_supply"
    if ps_root.is_dir():
        for p in sorted(ps_root.iterdir()):
            if read_text(p / "type") == "Battery":
                bat_pct = read_int(p / "capacity")
                bat_st = read_text(p / "status", "Unknown")
                uw = read_int(p / "power_now")
                if uw is not None:
                    bat_w = round(abs(uw) / 1_000_000.0, 2)
                break

    displays = probe_drm_displays(sysfs)
    connected = [d["connector"] for d in displays if d["status"] == "connected"]
    return {
        "cluster0_avg_mhz": round(sum(c0) / len(c0), 1) if c0 else 0.0,
        "cluster1_avg_mhz": round(sum(c1) / len(c1), 1) if c1 else 0.0,
        "peak_temp_c": round(max(temps), 1) if temps else 0.0,
        "battery_pct": bat_pct,
        "battery_w": bat_w,
        "battery_status": bat_st,
        "connected_displays": connected,
        "display_count": len(connected),
    }


def probe_orbit_server(orbit_url: str, timeout_s: float = 2.0) -> dict[str, Any]:
    """Non-blocking HTTP status check against a running 0RB1T host."""
    base = orbit_url.rstrip("/")
    for suffix in ("/api/status", "/api/state", "/"):
        url = base + suffix
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "sgl-0rb1t-bridge/1.0"})
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                code = resp.status
                body = resp.read(4096).decode("utf-8", errors="replace")
                parsed = None
                try:
                    parsed = json.loads(body)
                except ValueError:
                    pass
                return {
                    "reachable": True,
                    "url": url,
                    "http_status": code,
                    "json_keys": sorted(parsed.keys())[:10] if isinstance(parsed, dict) else [],
                }
        except urllib.error.HTTPError as e:
            if e.code < 500 and suffix != "/":
                continue
            return {"reachable": False, "url": url, "error": f"HTTP {e.code}"}
        except Exception as e:
            if suffix != "/":
                continue
            return {"reachable": False, "url": url, "error": str(e)[:120]}
    return {"reachable": False, "url": base, "error": "unreachable"}


def mock_bridge_frame(orbit_url: str) -> dict[str, Any]:
    return {
        "timestamp_utc": utc_now(),
        "source": "mock",
        "orbit": {"reachable": True, "url": f"{orbit_url.rstrip('/')}/api/status", "http_status": 200, "json_keys": ["epoch_utc", "objects", "stations"]},
        "hardware": {
            "cluster0_avg_mhz": 2188.8,
            "cluster1_avg_mhz": 3840.0,
            "peak_temp_c": 58.4,
            "battery_pct": 100,
            "battery_w": 0.0,
            "battery_status": "Full",
            "connected_displays": ["card0-DP-1", "card0-DP-2", "card0-DP-3"],
            "display_count": 3,
        },
    }


def render_panel(frame: dict[str, Any]) -> str:
    orb = frame["orbit"]
    hw = frame["hardware"]
    disp_str = ", ".join(hw["connected_displays"]) if hw["connected_displays"] else "none"
    return "\n".join([
        "=" * 74,
        " 0RB1T ORBITAL RESEARCH WORKSTATION // YOGA 83QR TELEMETRY BRIDGE",
        f" UTC: {frame['timestamp_utc']} | SRC: {frame['source']}",
        "=" * 74,
        f" [0RB1T HOST ] Reachable: {orb['reachable']} | Endpoint: {orb.get('url', 'n/a')}",
        f" [DISPLAYS   ] Active ({hw['display_count']}): {disp_str}",
        f" [ORYON CPU  ] Cluster0: {hw['cluster0_avg_mhz']:6.1f} MHz | Cluster1: {hw['cluster1_avg_mhz']:6.1f} MHz",
        f" [THERM/PWR  ] Peak: {hw['peak_temp_c']:5.1f} C | Bat: {hw['battery_pct']}% ({hw['battery_status']}, {hw['battery_w']}W)",
        "=" * 74,
    ])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", choices=("tui", "snapshot", "mock"), default="snapshot")
    ap.add_argument("--orbit-url", default="http://127.0.0.1:8080")
    ap.add_argument("--interval", type=float, default=2.0)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    stop = False

    def _sig(_s, _f):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _sig)
    signal.signal(signal.SIGTERM, _sig)

    while not stop:
        if args.mode == "mock":
            frame = mock_bridge_frame(args.orbit_url)
        else:
            frame = {
                "timestamp_utc": utc_now(),
                "source": "live",
                "orbit": probe_orbit_server(args.orbit_url),
                "hardware": probe_hardware_summary(),
            }

        if args.json or args.mode == "snapshot":
            print(json.dumps(frame, indent=2))
            if args.once or args.mode in ("snapshot", "mock"):
                break
        else:
            if args.mode == "tui" and not args.once and sys.stdout.isatty():
                sys.stdout.write("\033[2J\033[H")
            print(render_panel(frame), flush=True)
            if args.once or args.mode == "mock":
                break
        time.sleep(max(0.5, args.interval))
    return 0


if __name__ == "__main__":
    sys.exit(main())
