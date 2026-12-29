# Power management for the Lenovo Yoga Slim 7x Gen 11 (83QR / Mahua)

| File | Installed as |
| --- | --- |
| `sgl-power` | `/usr/local/sbin/sgl-power` (755) |
| `sgl-power.service` | `/etc/systemd/system/sgl-power.service` (644), enabled |
| `90-sgl-power.rules` | `/etc/udev/rules.d/90-sgl-power.rules` (644) |

## Profiles

| Knob | `ultra-battery` | `balanced` | `performance` |
| --- | --- | --- | --- |
| CPUFreq governor | `powersave` (fallback `schedutil`) | `schedutil` | `performance` (fallback `schedutil`) |
| CPU max freq cap | 70% of `cpuinfo_max_freq` | 100% | 100% |
| PCIe ASPM policy | `powersupersave` | `powersave` | `performance` |
| PCI runtime PM | `auto` | `auto` | `on` |
| NVMe APST max latency | `25000` us (`auto`) | `5500` us (`auto`) | `0` us (`on`) |
| Wi-Fi power save (`iw`) | `on` | `on` | `off` |
| USB autosuspend | `auto` (`1000` ms, skip HID) | `auto` (`2000` ms, skip HID) | `on` (disabled) |
| OLED backlight cap | 45% of `max_brightness` (only lowers) | 80% of `max_brightness` (only lowers) | uncapped |
| VM writeback / laptop mode | `6000` cs / `5` | `1500` cs / `2` | `500` cs / `0` |
| Power-efficient workqueue | `Y` | `Y` | `N` |

## Usage

```sh
sgl-power status
sudo sgl-power ultra-battery
sudo sgl-power balanced
sudo sgl-power performance
sudo sgl-power auto
```

`sgl-power status` reports live battery wattage and remaining time from `/sys/class/power_supply/*` (`qcom-battmgr-bat`), QCOM RPMH `CXSD`/`AOSD`/`DDR` sleep residency from `/sys/kernel/debug/qcom_stats` (or `/sys/devices/platform/*qcom_stats*`), asymmetric CPU cluster frequencies and governors (`policy0` / `policy6`), PCIe ASPM policy, NVMe APST state, `iw` Wi-Fi power save, USB autosuspend counts, and OLED backlight percentage.

Optional overrides can be placed in `/etc/default/sgl-power`:

```sh
SGL_POWER_AC_PROFILE=balanced
SGL_POWER_BAT_PROFILE=ultra-battery
SGL_POWER_OLED_CAP_ULTRA=45
SGL_POWER_OLED_CAP_BALANCED=80
SGL_POWER_USB_DELAY_ULTRA=1000
SGL_POWER_USB_DELAY_BALANCED=2000
SGL_POWER_POLL_INTERVAL=60
```

## Install and remove

```sh
sudo install -m 755 host/power/sgl-power /usr/local/sbin/sgl-power
sudo install -m 644 host/power/sgl-power.service /etc/systemd/system/sgl-power.service
sudo install -m 644 host/power/90-sgl-power.rules /etc/udev/rules.d/90-sgl-power.rules
sudo udevadm control --reload-rules
sudo systemctl daemon-reload
sudo systemctl enable --now sgl-power.service
```

To remove:

```sh
sudo systemctl disable --now sgl-power.service
sudo rm -f /usr/local/sbin/sgl-power /etc/systemd/system/sgl-power.service /etc/udev/rules.d/90-sgl-power.rules
sudo udevadm control --reload-rules
sudo systemctl daemon-reload
```

## Verification status

- Verified in build environment: POSIX shell syntax (`sh -n` / `bash -n`), unit/CLI execution against mocked sysfs/procfs/debugfs trees (profile transitions, `--if-changed`, OLED cap floor, USB HID preservation, battery wattage calculation, and RPMH `CXSD`/`AOSD` residency parsing), and repository verification checks (`verify_branch.py`).
- Pending physical Yoga 83QR hardware validation: live `qcom-battmgr-bat` telemetry, `qcom_stats` `CXSD`/`AOSD` residency counters, `pcie4` (`ath12k`) / `pcie5` (NVMe) ASPM `powersupersave` link stability, and udev AC/USB-PD plug/unplug switching.
