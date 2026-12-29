# Yoga Slim 7x Gen 11 Embedded Controller (`lenovo-yoga-slim7x-gen11-ec`)

Host helper and udev permissions for the mainline Lenovo Yoga Slim 7x Gen 11 EC driver (`drivers/platform/arm64/lenovo-yoga-slim7x-gen11-ec.c`, attached at `&i2c9` `embedded-controller@70`).

| File | Installed as |
| --- | --- |
| `sgl-ec-ctl` | `/usr/local/bin/sgl-ec-ctl` (`755`) |
| `90-sgl-ec.rules` | `/etc/udev/rules.d/90-sgl-ec.rules` (`644`) |

## Kernel & Device Tree Prerequisites

- Driver: `CONFIG_EC_LENOVO_YOGA_SLIM7X_GEN11` (`=y` or `=m`), along with `CONFIG_HWMON`, `CONFIG_LEDS_CLASS`, `CONFIG_LEDS_TRIGGERS`, `CONFIG_INPUT`, and `CONFIG_SND_CTL_LED` (selected when `SND=y` for the `audio-micmute` LED trigger).
- Device tree: `embedded-controller@70` (`compatible = "lenovo,yoga-slim7x-gen11-ec"`) on `&i2c9` with interrupt `&tlmm 66 IRQ_TYPE_EDGE_FALLING` and `ec_int_n_default` pull-up; TLMM GPIO 65 remains reserved (`<65 1>`) to protect EC reset.

## Exposed Sysfs Interfaces

- **Hwmon (`yoga_slim7x_ec`)** at `/sys/class/hwmon/hwmon*/`:
  - Up to 6 thermistors (`temp1_input`..`temp6_input`, millidegrees C; channels reporting `0` or `> 120` C at probe are hidden): `Charger A`, `CPU VR`, `5V rail`, `Ambient`, `Charger B`, `Thermistor 6`.
  - Fan speed (`fan1_input`, RPM in multiples of 100): `CPU fan`.
  - All hwmon attributes are `0444` (world-readable).
- **Keyboard backlight (`platform::kbd_backlight`)** at `/sys/class/leds/platform::kbd_backlight/`:
  - `brightness` (`0` = off, `1` = low, `2` = high; `max_brightness` = `2`; EC auto level `3` reads back as `2`).
- **Fn-lock (`fn_lock`)** at `/sys/bus/i2c/drivers/lenovo-yoga-slim7x-gen11-ec/*/fn_lock`:
  - `0` = media keys primary, `1` = F1–F12 primary. Pressing Fn+Esc triggers the EC interrupt, toggles the hardware state, and notifies sysfs (`sysfs_notify`).
- **Mic mute LED (`platform::micmute`)** at `/sys/class/leds/platform::micmute/`:
  - `brightness` (`0`/`1`, `max_brightness` = `1`), `default_trigger` = `audio-micmute`. Inspected read-only by `sgl-ec-ctl`.
- **Hotkeys input device**: `"Lenovo Yoga Slim 7x hotkeys"` (`KEY_MICMUTE`, `KEY_RFKILL`).

## Usage

After copying the two files into place and reloading udev:

```sh
sudo install -m 755 host/ec/sgl-ec-ctl /usr/local/bin/sgl-ec-ctl
sudo install -m 644 host/ec/90-sgl-ec.rules /etc/udev/rules.d/90-sgl-ec.rules
sudo udevadm control --reload
sudo udevadm trigger --subsystem-match=leds --subsystem-match=i2c
```

Examples:

```sh
sgl-ec-ctl                  # full status summary
sgl-ec-ctl temps            # read yoga_slim7x_ec thermistors
sgl-ec-ctl fan              # read CPU fan RPM
sgl-ec-ctl kbd              # print current keyboard backlight level (0..2)
sgl-ec-ctl kbd cycle        # cycle 0 -> 1 -> 2 -> 0
sgl-ec-ctl kbd high         # set level 2 (also accepts 0, 1, 2, off, low, max, up, down)
sgl-ec-ctl fn-lock          # print Fn-lock state (0 or 1)
sgl-ec-ctl fn-lock toggle   # flip Fn-lock and print the new state
sgl-ec-ctl micmute          # inspect platform::micmute brightness and trigger
```

Optional XFCE keybinding for keyboard backlight cycling as user `yoga`:

```sh
xfconf-query -c xfce4-keyboard-shortcuts -p /commands/custom/XF86KbdBrightnessUp -n -t string -s "/usr/local/bin/sgl-ec-ctl kbd up"
xfconf-query -c xfce4-keyboard-shortcuts -p /commands/custom/XF86KbdBrightnessDown -n -t string -s "/usr/local/bin/sgl-ec-ctl kbd down"
```

## Verification Scope

- **Verified in sandbox (static + mock sysfs):**
  - `sh -n` and `bash -n` syntax validation on `host/ec/sgl-ec-ctl`.
  - Functional tests of `status`, `temps`, `fan`, `hwmon`, `kbd`, `fn-lock`, `micmute`, and error paths using temporary mock sysfs trees (`SGL_EC_HWMON_DIR`, `SGL_EC_LEDS_DIR`, `SGL_EC_I2C_DIR`).
  - Repository branch verifier (`tools/verify_branch.py`).
- **Not verified on hardware:**
  - Live execution against an actual `lenovo-yoga-slim7x-gen11-ec` EC on physical Lenovo Yoga Slim 7x Gen 11 (83QR) hardware.
  - Live `udevadm` rule matching and group `yoga` permission changes on physical `&i2c9` / `leds` kernel uevents.
