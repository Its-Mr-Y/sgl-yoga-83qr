# Space Grade Linux — Flight Computer Cockpit & Black-Box Harvester

| File | Installed as |
| --- | --- |
| `sgl-flight-cockpit` | `/usr/local/bin/sgl-flight-cockpit` (`0755`) |
| `sgl-flight-supervisor.service` | `/etc/systemd/system/` (`0644`, opt-in) |
| `sgl-pstore-harvest.service` | `/etc/systemd/system/` (`0644`, opt-in) |

## Usage

```sh
# Live Mission Control TUI (read-only)
sgl-flight-cockpit --mode tui --interval 1

# Single sanitized JSON telemetry snapshot (no serials, MACs, or UUIDs)
sgl-flight-cockpit --mode snapshot --json

# Offline deterministic simulation (no hardware required)
sgl-flight-cockpit --mode mock --once

# Archive surviving warm-reboot crash/console logs from /sys/fs/pstore
sgl-flight-cockpit --mode harvest-pstore --archive-dir /var/lib/sgl-flight/pstore
```
