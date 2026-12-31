# Yoga 83QR RTC, Lid Sleep, Camera Privacy, Input & Safe `i2c0 @ 0x5b` Guide

This document covers the hardware compatibility and usability layer for the **Lenovo Yoga Slim 7x Gen 11 (83QR / Snapdragon X2E-80-100 Mahua)** in `feat/compat-rtc-ec-lid-input`:

- **PMK8850 RTC & SDAM NVMEM safety policy** (retaining [host/time-sync](../host/time-sync/README.md))
- **Hall lid switch (`SW_LID`) & `systemd-logind` suspend policy**
- **Camera privacy shutter (`SW_CAMERA_LENS_COVER`) & indicator LED**
- **I2C HID touchpad, keyboard, and touchscreen configuration**
- **Read-only diagnostic procedure for undocumented `i2c0 @ 0x5b`**

---

## Verification Status (Offline vs Physical 83QR Hardware)

**Verified offline in the build/test environment:**
- `hardware/glymur-lenovo-yoga-slim7x.dts` matches the pinned Linux `v7.4` upstream board DTS (`sha256: daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c`).
- [yoga-83qr-rtc-input.dtso](../hardware/overlays/yoga-83qr-rtc-input.dtso) compiles with `cpp-13` + `dtc` and merges cleanly onto the Mahua-adapted base DTB (`scripts/mahua.py`) via `fdtoverlay`.
- `scripts/check-input-rtc-dt.py` and `scripts/audit-v12.py` verify the merged DTB: 2x6 Mahua CPUs, cluster-2 PMIC exclusions, intact TLMM `gpio-reserved-ranges` including `<65 1>` (EC reset), `pmk8850_rtc` isolation, and all GPIO/LED/I2C HID nodes.
- `tests/test_rtc_input.py` validates overlay compilation/merging, DT audit rejection cases, [kernel/rtc-input.txt](../kernel/rtc-input.txt), [kas/yoga-83qr-input.yml](../kas/yoga-83qr-input.yml), [sgl-input-config_1.0.bb](../meta-sgl-lenovo-glymur/recipes-core/sgl-input/sgl-input-config_1.0.bb), shell syntax (`bash -n` / `sh -n`), and synthetic offline behavior of `sgl-privacy-watch` and `sgl-i2c0-probe-readonly`.

**Not yet verified on physical Yoga 83QR hardware:**
- Live `pmk8850_rtc` and `pmk8850_sdam_2` (`/sys/bus/nvmem/devices/*/nvmem`) contents on an 83QR unit.
- Live `SW_LID` (`TLMM 92`) event polarity/transitions and `s2idle` suspend/resume reliability.
- Live `SW_CAMERA_LENS_COVER` (`TLMM 99`) events, desktop notifications, and `white:indicator` LED (`TLMM 111`) behavior under SGL Xfce.
- `libinput` clickfinger, scroll, and Disable-While-Typing ergonomics on `i2c0@0x2c` + `i2c0@0x3a`.
- Physical `i2c0 @ 0x5b` ACK behavior or register dump via `--scan` / `--receive-byte` / `--probe-0x5b`.

---

## 1. PMK8850 RTC & SDAM NVMEM Safety

### Why `pmk8850_rtc` stays read-only (`qcom,no-alarm;`)

In Linux `v7.4` (`pmk8850.dtsi` and `glymur-lenovo-yoga-slim7x.dts`), PMIC USID `0x0` defines:
- `pmk8850_rtc: rtc@6100` (`compatible = "qcom,pmk8350-rtc"`, `reg = <0x6100>, <0x6200>`) with only `qcom,no-alarm;` (the alarm IRQ is owned by ADSP).
- `pmk8850_sdam_2: nvram@7100` (`compatible = "qcom,spmi-sdam"`, 256-byte window `0x00..0xff`) with **only one verified child cell**: `reboot_reason: reboot-reason@48 { reg = <0x48 0x1>; bits = <1 7>; };`.

In `drivers/rtc/rtc-pm8xxx.c`:
1. **`allow-set-time` is unsafe/unsupported here:** the PMIC hardware counter is protected/read-only under TZ/PMIC firmware; `rtc-pm8xxx` persists wall-clock adjustments as a 32-bit `offset` only when given a writable NVMEM cell (`nvmem-cell-names = "offset"`) or UEFI runtime variable storage (`qcom,uefi-rtc-info`).
2. **`qcom,uefi-rtc-info` breaks probe in SGL:** `pm8xxx_rtc_probe_offset()` checks `if (!efivar_is_available())` and, whenever `IS_ENABLED(CONFIG_EFI)` is true, returns `-EPROBE_DEFER`. SGL boots with EFI runtime services disabled / `CONFIG_EFIVAR_FS` disabled (`kernel/disabled-symbols.txt`, `scripts/hw-kernel.py`), so adding `qcom,uefi-rtc-info` would defer `pmk8850_rtc` indefinitely instead of falling back cleanly.
3. **Speculative `pmk8850_sdam_2` `offset` cells risk PMIC/PBS corruption:** no upstream Linux `v7.4` or `master` `pmk8850`, `glymur`, or `mahua` board defines a writable RTC `offset` cell in SDAM. `pm8xxx_rtc_write_nvmem_offset()` writes 4 bytes (`u32`) via `nvmem_cell_write()`. Writing 4 bytes to an unverified offset inside `nvram@7100` risks overwriting `reboot_reason` (`0x48`) or undocumented PBS/PMIC firmware scratch bytes.

### Active Persistence & Future Read-Only SDAM Audit

- **Active time persistence:** Keep [host/time-sync](../host/time-sync/README.md) (`sgl-time`, `sgl-time-restore.service`, `sgl-time-sync.service`, `50-sgl-time-sync`) enabled as the writable-time persistence layer.
- **Read-only SDAM inspection:** [kernel/rtc-input.txt](../kernel/rtc-input.txt) enables `RTC_CLASS`, `RTC_DRV_PM8XXX`, `NVMEM_SPMI_SDAM`, and `RTC_HCTOSYS` so `/sys/bus/nvmem/devices/*/nvmem` can be dumped read-only on physical 83QR (`sudo sgl-input-probe --dump-sdam`). Only after correlating SDAM dumps across cold boots and Windows/UEFI updates to prove a firmware-unused 4-byte offset should a future change add an `nvmem-cells` `"offset"` binding.

---

## 2. Lid Switch (`SW_LID`) & Suspend Policy

- **Devicetree:** `hardware/glymur-lenovo-yoga-slim7x.dts` defines `/gpio-keys/switch-lid` on `TLMM 92` (`GPIO_ACTIVE_LOW`, `hall_int_n_default` with `bias-disable`), reporting `EV_SW` / `SW_LID` with `wakeup-source` and `wakeup-event-action = <EV_ACT_DEASSERTED>` (wake on lid open). [yoga-83qr-rtc-input.dtso](../hardware/overlays/yoga-83qr-rtc-input.dtso) adds `debounce-interval = <15>;`.
- **Host / image configs:**
  - [host/input/50-sgl-lid-sleep.conf](../host/input/50-sgl-lid-sleep.conf) (`/etc/systemd/logind.conf.d/`) sets `HandleLidSwitch=suspend`, `HandleLidSwitchExternalPower=suspend`, `HandleLidSwitchDocked=ignore`, `LidSwitchIgnoreInhibited=no`, `HoldoffTimeoutSec=30s`, `IdleAction=ignore`.
  - [sgl-input-config_1.0.bb](../meta-sgl-lenovo-glymur/recipes-core/sgl-input/sgl-input-config_1.0.bb) installs `/etc/systemd/logind.conf.d/90-sgl-yoga.conf` (`HandlePowerKey=poweroff`, `HandlePowerKeyLongPress=ignore`, `HandleLidSwitch=suspend`, `HandleLidSwitchExternalPower=suspend`, `HandleLidSwitchDocked=ignore`, `HoldoffTimeoutSec=30s`).

> **Physical bring-up warning:** Unlike `x1e80100-lenovo-yoga-slim7x.dts`, upstream `glymur-lenovo-yoga-slim7x.dts` does not define a `gpio71` (`lid-pull-n-pins`) subnode on `hall_int_n_default`. Before relying on unattended lid-close suspend on physical 83QR hardware, check `evtest` on the `gpio-keys` event node to confirm `SW_LID` transitions (`1` on close, `0` on open) and verify `systemctl suspend` (`s2idle`) wakes cleanly. To temporarily disable lid sleep during testing, set `HandleLidSwitch=ignore` and run `systemctl kill -s HUP systemd-logind`.

---

## 3. Camera Privacy Switch & Indicator LED

- **Switch (`SW_CAMERA_LENS_COVER`):** `/gpio-keys/switch-camera-privacy` uses `TLMM 99` (`GPIO_ACTIVE_LOW`, `cam_privacy_default` with `bias-pull-up`), reporting `EV_SW` (`5`) / `SW_CAMERA_LENS_COVER` (`9`). [yoga-83qr-rtc-input.dtso](../hardware/overlays/yoga-83qr-rtc-input.dtso) sets `debounce-interval = <15>;` and keeps `wakeup-source` absent so toggling the shutter does not wake a suspended machine.
- **Privacy / Indicator LED:** `/leds/privacy-led` (`privacy_led`) uses `TLMM 111` (`GPIO_ACTIVE_HIGH`, `cam_indicator_en`), exposed at `/sys/class/leds/white:indicator` when `NEW_LEDS`, `LEDS_CLASS`, `LEDS_GPIO`, and `LEDS_TRIGGERS` are built in ([kernel/rtc-input.txt](../kernel/rtc-input.txt)). It defaults to `"off"` and retains `panic-indicator`.
- **Userspace handling:**
  - [host/input/sgl-privacy-watch](../host/input/sgl-privacy-watch) (`/usr/local/bin/sgl-privacy-watch`) discovers the `gpio-keys` device advertising `SW_CAMERA_LENS_COVER`, writes `covered` or `uncovered` atomically to `$XDG_RUNTIME_DIR/sgl-privacy/camera` (or `/run/sgl-privacy/camera`), and updates a single `notify-send` notification on transitions without polling. Use `sgl-privacy-watch --status` for one-shot queries.
  - `90-sgl-input.rules` in [sgl-input-config_1.0.bb](../meta-sgl-lenovo-glymur/recipes-core/sgl-input/sgl-input-config_1.0.bb) grants the `yoga` group write permission on `/sys/class/leds/white:indicator/brightness`. Note that `privacy_led` is the camera active indicator LED (`cam_indicator_en`), so `sgl-privacy-watch` intentionally does not drive it when the shutter changes.

---

## 4. Touchpad, Keyboard & Touchscreen (`i2c0` & `i2c8`)

| Bus (`400 kHz`) | DT Node | Addr / HID Desc | IRQ / Reset (`TLMM`) | Wakeup & Delay Policy |
| --- | --- | --- | --- | --- |
| `&i2c0` (`b80000.i2c`) | `touchpad@2c` | `0x2c` / `0x20` | `tlmm 3` (`LEVEL_LOW`) | `wakeup-source` enabled (`0-002c`) |
| `&i2c0` (`b80000.i2c`) | `keyboard@3a` | `0x3a` / `0x1` | `tlmm 67` (`LEVEL_LOW`) | `wakeup-source` enabled (`0-003a`) |
| `&i2c8` (`a80000.i2c`) | `touchscreen@14` | `0x14` / `0x1` | `tlmm 51` (`LEVEL_LOW`), reset `tlmm 48` | No `wakeup-source` (`8-0014`), `post-power-on-delay-ms = <200>` |

- **Kernel symbols ([kernel/rtc-input.txt](../kernel/rtc-input.txt)):** `I2C_HID_OF`, `HID_MULTITOUCH`, `KEYBOARD_GPIO`, `INPUT_EVDEV`, `I2C_CHARDEV`.
- **X11 / libinput / udev rules:**
  - [host/input/30-sgl-yoga-touchpad.conf](../host/input/30-sgl-yoga-touchpad.conf) (and `90-sgl-input.conf` in `sgl-input-config`) configure `libinput` tap-to-click (`lrm`), `clickfinger`, two-finger scroll, natural scrolling (`30-sgl-yoga-touchpad.conf`), and `DisableWhileTyping`.
  - `local-overrides.quirks` in [sgl-input-config_1.0.bb](../meta-sgl-lenovo-glymur/recipes-core/sgl-input/sgl-input-config_1.0.bb) sets `AttrKeyboardIntegration=internal` for `MatchBus=i2c` keyboards because ARM64 DT `i2c-hid-of` keyboards lack AT/PS2 internal-keyboard heuristics needed for `DisableWhileTyping`.
  - `90-sgl-input.rules` enforces `power/wakeup="enabled"` on `0-002c` / `0-003a` and `power/wakeup="disabled"` on `8-0014`.

---

## 5. Safe Read-Only Probe Guide for `i2c0 @ 0x5b`

`hardware/glymur-lenovo-yoga-slim7x.dts` contains `/* Something @ 0x5b */` on `&i2c0`. It is intentionally left **unbound** in [yoga-83qr-rtc-input.dtso](../hardware/overlays/yoga-83qr-rtc-input.dtso).

### Safety Invariants (Never Violate)

- **Never touch TLMM GPIO 65:** `&tlmm` reserves `<65 1>` for EC reset (`need to unplug the battery if asserted`), enforced by `scripts/mahua.py`, `scripts/audit-v12.py`, and `scripts/check-input-rtc-dt.py`.
- **Never send I2C writes to `0x5b`:** Do **not** run `i2cset`, `i2ctransfer` writes, or `i2cdetect -q` (SMBus Quick Write, which mutates state or wedges chips on some I2C slaves).
- **Distinguish `i2cget` modes:**
  - `i2cget -y <bus> 0x5b` (no register argument) issues **SMBus Receive Byte** — a pure read with zero write cycles.
  - `i2cget -y <bus> 0x5b <reg>` issues a 1-byte write (`<reg>` pointer) followed by a repeated-start read. Only use register-addressed reads after confirming the device is unbound and responds cleanly to read-byte probing.

### Escalating Read-Only Probe Procedure on Physical Hardware

1. **Zero-bus-traffic sysfs and Devicetree check (safe at any time):**
   ```sh
   sgl-i2c0-probe-readonly
   # or if using sgl-input-config:
   sgl-input-probe
   ```
   Resolves `b80000.i2c`, lists bound I2C/HID devices (`0x2c`, `0x3a`), checks `gpio-keys` switch capabilities, and prints read-only RTC/NVMEM metadata.
2. **SMBus Receive-Byte bus scan (`-r`, never `-q`):**
   ```sh
   sudo sgl-i2c0-probe-readonly --scan
   ```
   Runs `i2cdetect -y -r <bus>` (Requires `CONFIG_I2C_CHARDEV=y` and `i2c-tools`). Record whether `0x5b` ACKs (`5b`) or stays `--` / `UU`.
3. **Current-address Receive-Byte read on unbound `0x5b`:**
   ```sh
   sudo sgl-i2c0-probe-readonly --receive-byte
   ```
   Refuses to run if `0x5b` already has a bound kernel driver, and executes `i2cget -y <bus> 0x5b` with **no** register-pointer write.
4. **Combined image-side scan + receive-byte check via `sgl-input-probe` (zero write bytes):**
   ```sh
   sudo sgl-input-probe --probe-0x5b
   ```
   Runs `i2cdetect -y -r 0` (SMBus read-byte scan) and `i2cget -y 0 0x5b` (current-address receive-byte read with zero write bytes) if `0-005b` is unbound. Only after confirming an unbound, ACKing slave is safe to address should you manually query specific registers and cross-reference ACPI/UEFI DSDT entries before proposing a DT binding.

---

## 6. Branch Inventory & Local Verification

| File | Role |
| --- | --- |
| [hardware/overlays/yoga-83qr-rtc-input.dtso](../hardware/overlays/yoga-83qr-rtc-input.dtso) | DT overlay: `pmk8850_rtc` guard, `gpio-keys` debounce/wake, `privacy_led`, `i2c0`/`i2c8` HID wakeup & delay |
| [scripts/check-input-rtc-dt.py](../scripts/check-input-rtc-dt.py) | Standalone compiled-DTB / `.img` validator (`audit-v12` + GPIO 65 + RTC/SDAM + GPIO/LED/I2C HID) |
| [kernel/rtc-input.txt](../kernel/rtc-input.txt) | Built-in kernel symbols (`RTC_DRV_PM8XXX`, `NVMEM_SPMI_SDAM`, LEDs, `KEYBOARD_GPIO`, `I2C_HID_OF`, `I2C_CHARDEV`) |
| [kas/yoga-83qr-input.yml](../kas/yoga-83qr-input.yml) | Additive Kas profile adding `sgl-input-config`, `i2c-tools`, and `evtest` |
| [host/input/README.md](../host/input/README.md) | Host install guide for `30-sgl-yoga-touchpad.conf`, `50-sgl-lid-sleep.conf`, `sgl-privacy-watch`, `sgl-i2c0-probe-readonly` |
| [meta-sgl-lenovo-glymur/recipes-core/sgl-input/sgl-input-config_1.0.bb](../meta-sgl-lenovo-glymur/recipes-core/sgl-input/sgl-input-config_1.0.bb) | Yocto recipe installing `90-sgl-yoga.conf`, `90-sgl-input.rules`, `90-sgl-input.conf`, `local-overrides.quirks`, and `sgl-input-probe` |
| [tests/test_rtc_input.py](../tests/test_rtc_input.py) | Unit tests for `dtc`+`fdtoverlay`, `check-input-rtc-dt.py`, kernel/kas/recipe contracts, and host scripts/configs |

Run the branch tests locally:

```sh
python3 -m unittest tests/test_rtc_input.py
```
