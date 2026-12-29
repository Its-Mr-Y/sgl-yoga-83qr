# USB-C DisplayPort Alt-Mode & Dock Host Helpers

Host-side display hotplug, Type-C/UCSI diagnostics, and udev rules for the Lenovo Yoga Slim 7x Gen 11 (83QR) with USB-C DisplayPort Alt-Mode monitors and USB-C docks (such as the Dell WD19).

| File | Installed as |
| --- | --- |
| `sgl-dock-display` | `/usr/local/bin/sgl-dock-display` (755) |
| `sgl-usbc-diag` | `/usr/local/bin/sgl-usbc-diag` (755) |
| `sgl-dock-display.service` | `/etc/systemd/system/sgl-dock-display.service` (644) |
| `90-sgl-dock.rules` | `/etc/udev/rules.d/90-sgl-dock.rules` (644) |

## Install

```sh
install -m 755 host/dock/sgl-dock-display /usr/local/bin/sgl-dock-display
install -m 755 host/dock/sgl-usbc-diag /usr/local/bin/sgl-usbc-diag
install -m 644 host/dock/sgl-dock-display.service /etc/systemd/system/sgl-dock-display.service
install -m 644 host/dock/90-sgl-dock.rules /etc/udev/rules.d/90-sgl-dock.rules
systemctl daemon-reload
udevadm control --reload-rules
```

Optional XFCE display-key binding as `yoga`:

```sh
xfconf-query -c xfce4-keyboard-shortcuts -p /commands/custom/XF86Display \
    -n -t string -s "/usr/local/bin/sgl-dock-display extend"
```

## `sgl-dock-display`

`sgl-dock-display` parses `xrandr --query` across the internal `eDP*` panel and external `DP-*` / `DP-*-*` (DisplayPort MST) / `HDMI-*` outputs:

- **Internal eDP safety**: Whenever no external displays are connected (including when an external dock or DP cable is unplugged while `external` mode was active), `sgl-dock-display` enables `eDP` (`--auto --primary`) and powers off stale disconnected CRTCs so the laptop screen is never left black.
- **External-only protection**: `sgl-dock-display external` activates external monitors first and only disables `eDP` after `xrandr` succeeds.
- **Layouts**: `extend` (default, `--right-of` chained left-to-right; override via `SGL_DOCK_EXTEND_DIR`), `mirror`, `external`, `internal`, and `status`.
- **Udev & systemd dispatch**: `90-sgl-dock.rules` triggers `systemctl --no-block start sgl-dock-display.service` on `drm` `HOTPLUG=1` change events and `typec_partner` removals so `udevd` finishes broadcasting the uevent to Xorg before `xrandr` runs and udev workers never block. `sgl-dock-display` discovers `DISPLAY` and `yoga`'s `XAUTHORITY` (including LXDM auth files), uses a shared runtime lock directory across root and `yoga` invocations to coalesce bursty hotplug or `XF86Display` events, and exits cleanly if Xorg is not running yet.

## `sgl-usbc-diag`

`sgl-usbc-diag` performs a read-only audit of:

- Kernel and Device Tree identity (and `/proc/config.gz` when available)
- SOCCP `remoteproc` state, `pmic_glink` platform/auxiliary bindings, and `qcom-battmgr-*` liveness
- `/sys/class/typec/port*` roles, orientation, PD revision, partner identity, and Alt-Mode SVIDs
- USB controllers, QMP PHYs, `smb2370` repeaters, `usb_role` switches, attached USB devices, and `devices_deferred`
- `/sys/class/drm/card*-*` connector states and modes
- Dock USB Ethernet (`r8152`, `cdc_ether`, `cdc_ncm`, `ax88179_178a`) and ALSA/USB sound cards
- `dmesg` lines matching UCSI, `pmic_glink`, DP/eDP, PHY, `smb2370`, and `r8152`

Pass `--strict` to exit non-zero if any `[FAIL]` condition is found.

## Remove

```sh
rm -f /etc/udev/rules.d/90-sgl-dock.rules \
      /etc/systemd/system/sgl-dock-display.service \
      /usr/local/bin/sgl-dock-display \
      /usr/local/bin/sgl-usbc-diag
systemctl daemon-reload
udevadm control --reload-rules
```

## Verification status

- **Static & synthetic host tests (verified)**: Shell syntax (`sh -n`) and isolated mock-`xrandr` / mock-sysfs / mock-`dmesg` tests covering `extend`, `mirror`, `external`, internal `eDP` rescue on disconnect, `--udev` missing-X handling, and `sgl-usbc-diag` healthy vs. `PPM init failed` reporting.
- **Physical Yoga 83QR hardware (not yet verified)**: End-to-end UCSI PPM registration, USB-C DP Alt-Mode link training across all three ports, Dell WD19 MST multi-monitor hotplug, `r8152` dock Ethernet, and dock USB audio have not yet been tested on the physical laptop with these files installed.
