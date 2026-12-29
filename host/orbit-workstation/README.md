# Triple USB-C Display & 0RB1T Orbital Research Workstation

| File | Installed as |
| --- | --- |
| `sgl-triple-display` | `/usr/local/bin/sgl-triple-display` (`0755`) |
| `sgl-orbit-workstation` | `/usr/local/bin/sgl-orbit-workstation` (`0755`) |
| `sgl-0rb1t-bridge.py` | `/usr/local/bin/sgl-0rb1t-bridge.py` (`0755`) |
| `sgl-orbit-workstation.desktop` | `/home/yoga/.local/share/applications/` (`0644`) |
| `95-sgl-triple-display.rules` | `/etc/udev/rules.d/` (`0644`, opt-in) |

## Quick Commands

```sh
# Check DPU Layer Mixer & HBR3 bandwidth budgets for 2-cable MST vs 3-cable SST
sgl-triple-display --budget

# Preview (dry-run) 2-cable Dell WD19 MST + direct USB-C->DP layout
sgl-triple-display --profile dock-2cable-mst

# Apply 3-monitor clamshell layout (disables internal OLED safely only if >=1 external DP is active)
sgl-triple-display --profile clamshell-3x --apply

# Check 0RB1T + sgl-space-lab prerequisites
sgl-orbit-workstation --check-prereqs

# Preview 3-screen 0RB1T + sgl-space-lab + telemetry launch plan (pass --launch on X11)
sgl-orbit-workstation --layout 3-screen
```
