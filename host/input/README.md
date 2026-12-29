# Host input, lid, privacy switch, and read-only I2C0 diagnostics (83QR)

Userspace configuration and helper utilities for Lenovo Yoga Slim 7x Gen 11 (83QR / Mahua) input, lid-switch sleep, camera privacy feedback, and safe `i2c0 @ 0x5b` inspection.

| File | Installed as | Purpose |
| --- | --- | --- |
| `30-sgl-yoga-touchpad.conf` | `/etc/X11/xorg.conf.d/` (644) | X11/libinput touchpad defaults (`i2c0@0x2c`) |
| `50-sgl-lid-sleep.conf` | `/etc/systemd/logind.conf.d/` (644) | `systemd-logind` lid-switch suspend policy (`SW_LID`) |
| `sgl-privacy-watch` | `/usr/local/bin/` (755) | Monitors `SW_CAMERA_LENS_COVER` and updates status/bubbles |
| `sgl-i2c0-probe-readonly` | `/usr/local/sbin/` (755) | Strictly read-only `i2c0` / `0x5b` / RTC / switch inspector |

## Kernel & Devicetree Prerequisites

- **Kernel symbols:** [kernel/rtc-input.txt](../../kernel/rtc-input.txt) adds `RTC_CLASS`, `RTC_DRV_PM8XXX`, `NVMEM_SPMI_SDAM`, `RTC_HCTOSYS`, `NEW_LEDS`, `LEDS_CLASS`, `LEDS_GPIO`, `LEDS_TRIGGERS`, `KEYBOARD_GPIO`, `INPUT_EVDEV`, `I2C_HID_OF`, `HID_MULTITOUCH`, and `I2C_CHARDEV`.
- **DT overlay:** [hardware/overlays/yoga-83qr-rtc-input.dtso](../../hardware/overlays/yoga-83qr-rtc-input.dtso) adds switch debounce (`15` ms) while keeping the pinned `hardware/glymur-lenovo-yoga-slim7x.dts` unmodified.
- **RTC persistence:** Keep [host/time-sync](../time-sync/README.md) active. `pmk8850_rtc` remains read-only (`qcom,no-alarm`, no `allow-set-time`, no `qcom,uefi-rtc-info`, and no speculative `pmk8850_sdam_2` offset cell) because only `reboot_reason@48` (`bits = <1 7>`) is verified in `pmk8850.dtsi` and writing a 4-byte offset to an unverified SDAM address risks corrupting PMIC/PBS state.

## Touchpad (`30-sgl-yoga-touchpad.conf`)

Configures `libinput` for the `i2c0@0x2c` clickpad (`MatchIsTouchpad "on"`): tap-to-click (`lrm`), clickfinger, two-finger natural scrolling, and disable-while-typing (for `keyboard@3a` on `i2c0@0x3a`).

- Edit `Option "NaturalScrolling" "false"` if traditional scroll direction is preferred.
- The `i2c8@0x14` touchscreen (`post-power-on-delay-ms = <200>`, no `wakeup-source`) uses `libinput` defaults without overriding touchpad-only rules.

## Lid Switch (`50-sgl-lid-sleep.conf`)

Configures `systemd-logind` to suspend on lid close (`HandleLidSwitch=suspend`, `HandleLidSwitchExternalPower=suspend`) and ignore lid close when docked (`HandleLidSwitchDocked=ignore`), with a 30-second holdoff after boot/resume.

> **Hardware caveat:** Unlike `x1e80100-lenovo-yoga-slim7x.dts`, the upstream `glymur-lenovo-yoga-slim7x.dts` has no `gpio71` (`lid-pull-n-pins`) node on `switch-lid` (TLMM 92). Verify `SW_LID` transitions with `evtest` and test `systemctl suspend` (`s2idle`) on the physical 83QR before relying on lid-close suspend. If needed during bring-up, temporarily set `HandleLidSwitch=ignore` and run `systemctl kill -s HUP systemd-logind`.

## Camera Privacy Switch (`sgl-privacy-watch`)

Monitors `EV_SW` (`5`) / `SW_CAMERA_LENS_COVER` (`9`) on the `gpio-keys` device (TLMM 99 `GPIO_ACTIVE_LOW`), writes `covered` or `uncovered` atomically to `$XDG_RUNTIME_DIR/sgl-privacy/camera` (or `/run/sgl-privacy/camera`), and replaces a single `notify-send` bubble per transition.

- Query current switch state without starting a watcher:
  ```sh
  sgl-privacy-watch --status
  ```
- Run in the user Xfce session (or via an autostart `.desktop` entry):
  ```sh
  sgl-privacy-watch --syslog &
  ```
- Note: `privacy_led` (`TLMM 111`, `/sys/class/leds/white:indicator`) is the camera indicator LED (`cam_indicator_en`, `panic-indicator`), so `sgl-privacy-watch` does not toggle it when the lens shutter moves.

## Safe Read-Only Probe Guide for `i2c0 @ 0x5b` (`sgl-i2c0-probe-readonly`)

`hardware/glymur-lenovo-yoga-slim7x.dts` notes `/* Something @ 0x5b */` on `&i2c0` (`b80000.i2c`, 400 kHz). Never send blind I2C writes (`i2cset`, `i2ctransfer` writes, `i2cdetect -q` quick-write, or `i2cget <bus> 0x5b <reg>` which writes a register address byte) to an unidentified chip.

1. **Zero-traffic sysfs/devicetree inspection (default):**
   ```sh
   sgl-i2c0-probe-readonly
   ```
   Resolves `b80000.i2c`, lists bound I2C/HID devices (`0x2c`, `0x3a`), checks `gpio-keys` `capabilities/sw`, and prints read-only RTC/NVMEM metadata.
2. **Optional SMBus Receive-Byte scan (`i2cdetect -y -r`):**
   ```sh
   sudo sgl-i2c0-probe-readonly --scan
   ```
   Uses `-r` (SMBus Receive Byte) exclusively; never uses `-q` (quick-write).
3. **Optional current-address receive byte on unbound `0x5b`:**
   ```sh
   sudo sgl-i2c0-probe-readonly --receive-byte
   ```
   Refuses to run if `0x5b` has a bound kernel driver, and invokes `i2cget -y <bus> 0x5b` with **no** register-address argument (pure read, zero writes).

## Verification Scope & Removal

- **Verified offline (in WSL / host tooling):**
  - `bash -n` syntax validation on `sgl-privacy-watch` and `sgl-i2c0-probe-readonly`.
  - Synthetic offline tests of `sgl-privacy-watch` (24-byte `EV_SW`/`SW_CAMERA_LENS_COVER` binary event stream, state transition deduplication, status file creation, `--status` fallback) and `sgl-i2c0-probe-readonly` (mock sysfs/devicetree tree resolution for `b80000.i2c`, `0x2c`/`0x3a`, unbound `0x5b` guard).
  - Static DTB/overlay audit via `scripts/check-input-rtc-dt.py`.
- **Not yet verified on physical Yoga 83QR hardware:**
  - Actual `libinput` touchpad clickfinger/palm-rejection feel on `i2c0@0x2c`.
  - Live `SW_LID` (TLMM 92) event polarity and `s2idle` suspend/resume reliability.
  - Live `SW_CAMERA_LENS_COVER` (TLMM 99) events and desktop notification rendering under SGL Xfce.
  - Physical `i2c0 @ 0x5b` ACK response under `--scan` / `--receive-byte`.

To remove: delete the four installed files under `/etc/X11/xorg.conf.d/`, `/etc/systemd/logind.conf.d/`, `/usr/local/bin/`, and `/usr/local/sbin/`, then run `systemctl kill -s HUP systemd-logind`.
