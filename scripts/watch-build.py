"""Optionally keep a plugged-in Windows builder awake while the WSL log advances."""
import ctypes
from pathlib import Path
import sys
import time

LOG = Path(__file__).resolve().parents[1] / "work" / "wsl-build.log"


def active(log, now):
    # Kernel compilation with make -s can be quiet for an extended period.
    if not log.is_file() or now - log.stat().st_mtime > 45 * 60:
        return False
    with log.open("rb") as f:
        f.seek(max(0, log.stat().st_size - 4096))
        tail = f.read().decode("utf-8", "replace")
    return bool(tail.strip()) and not any(
        line.startswith(("Verified copy:", "Build stopped:", "run-wsl:", "Launcher finished:"))
        for line in tail.splitlines()
    )


def watch():
    if sys.platform != "win32":
        sys.exit("Run with Windows Python, outside WSL.")
    api = ctypes.windll.kernel32
    power = (ctypes.c_ubyte * 12)()
    deadline = time.monotonic() + 12 * 3600
    first = True
    while time.monotonic() < deadline and active(LOG, time.time()):
        if not api.GetSystemPowerStatus(ctypes.byref(power)) or power[0] != 1:
            break
        # ES_SYSTEM_REQUIRED without ES_CONTINUOUS resets only the idle timer.
        # No power plan change, display request, wake timer or lid override.
        if not api.SetThreadExecutionState(1):
            sys.exit("Windows declined the idle timer request.")
        if first:
            print("AC connected. Resetting system idle timer during the WSL build.", flush=True)
            first = False
        time.sleep(45)
    print("Stopped watching this build.")


if __name__ == "__main__":
    watch()
