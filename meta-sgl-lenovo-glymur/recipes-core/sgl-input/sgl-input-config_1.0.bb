SUMMARY = "Yoga 83QR input, lid/privacy switch, logind, and safe I2C probe config"
LICENSE = "CLOSED"
COMPATIBLE_MACHINE = "^yoga-83qr$"
PACKAGE_ARCH = "${MACHINE_ARCH}"

SRC_URI = ""
S = "${WORKDIR}"

RDEPENDS:${PN} = "busybox udev"
RRECOMMENDS:${PN} = "i2c-tools evtest"

do_install() {
    install -d ${D}${sysconfdir}/systemd/logind.conf.d
    install -d ${D}${sysconfdir}/udev/rules.d
    install -d ${D}${sysconfdir}/X11/xorg.conf.d
    install -d ${D}${sysconfdir}/libinput
    install -d ${D}${sbindir}
    install -d ${D}${datadir}/sgl-input

    cat <<'EOF' > ${D}${sysconfdir}/systemd/logind.conf.d/90-sgl-yoga.conf
# Lenovo Yoga Slim 7x Gen 11 (83QR / Mahua) systemd-logind switch policy.
# Hardware sources:
#   - pmk8850_pon/pon_pwrkey: KEY_POWER
#   - gpio-keys/switch-lid (TLMM 92): EV_SW / SW_LID
#   - gpio-keys/switch-camera-privacy (TLMM 99): EV_SW / SW_CAMERA_LENS_COVER
# Note: Glymur DT omits x1e80100's gpio71 lid-pull-n-pins subnode; verify
# SW_LID events with evtest on physical 83QR before relying on lid suspend.
[Login]
HandlePowerKey=poweroff
HandlePowerKeyLongPress=ignore
HandleLidSwitch=suspend
HandleLidSwitchExternalPower=suspend
HandleLidSwitchDocked=ignore
LidSwitchIgnoreInhibited=no
HoldoffTimeoutSec=30s
IdleAction=ignore
EOF
    chmod 0644 ${D}${sysconfdir}/systemd/logind.conf.d/90-sgl-yoga.conf

    cat <<'EOF' > ${D}${sysconfdir}/udev/rules.d/90-sgl-input.rules
# Yoga 83QR (Mahua) privacy LED and I2C HID wakeup policy.

# Camera privacy indicator LED (TLMM 111 -> /sys/class/leds/white:indicator).
# Allow the local yoga user (created at first-boot setup) to update state.
ACTION=="add", SUBSYSTEM=="leds", KERNEL=="white:indicator", RUN+="/bin/sh -c 'chgrp yoga /sys%p/brightness 2>/dev/null && chmod g+w /sys%p/brightness || true'"

# Keep I2C HID touchpad (i2c0@0x2c) and keyboard (i2c0@0x3a) enabled as wakeup sources.
ACTION=="add", SUBSYSTEM=="i2c", KERNEL=="0-002c|0-003a", TEST=="power/wakeup", ATTR{power/wakeup}="enabled"

# Prevent touchscreen (i2c8@0x14) from waking the laptop while closed or in transit.
ACTION=="add", SUBSYSTEM=="i2c", KERNEL=="8-0014", TEST=="power/wakeup", ATTR{power/wakeup}="disabled"
EOF
    chmod 0644 ${D}${sysconfdir}/udev/rules.d/90-sgl-input.rules

    cat <<'EOF' > ${D}${sysconfdir}/X11/xorg.conf.d/90-sgl-input.conf
# Lenovo Yoga Slim 7x Gen 11 (83QR / Mahua) Xorg libinput defaults.
# Sorts after /etc/X11/xorg.conf.d/20-yoga.conf and distro 40-libinput.conf.

Section "InputClass"
    Identifier "Yoga 83QR I2C Touchpad"
    MatchIsTouchpad "on"
    MatchDevicePath "/dev/input/event*"
    Driver "libinput"
    Option "Tapping" "on"
    Option "TappingDrag" "on"
    Option "ClickMethod" "clickfinger"
    Option "ScrollMethod" "twofinger"
    Option "DisableWhileTyping" "on"
EndSection

Section "InputClass"
    Identifier "Yoga 83QR I2C Touchscreen"
    MatchIsTouchscreen "on"
    MatchDevicePath "/dev/input/event*"
    Driver "libinput"
    Option "CalibrationMatrix" "1 0 0 0 1 0 0 0 1"
EndSection

Section "InputClass"
    Identifier "Yoga 83QR I2C Keyboard"
    MatchIsKeyboard "on"
    MatchDevicePath "/dev/input/event*"
    Driver "libinput"
EndSection
EOF
    chmod 0644 ${D}${sysconfdir}/X11/xorg.conf.d/90-sgl-input.conf

    cat <<'EOF' > ${D}${sysconfdir}/libinput/local-overrides.quirks
# Local libinput quirks for Lenovo Yoga Slim 7x Gen 11 (83QR / Mahua).
# ARM64 Device Tree i2c-hid-of keyboards lack PS/2 AT-keyboard heuristics;
# mark the internal I2C keyboard so Disable-While-Typing pairs with i2c0@0x2c.
# Inspect active quirks on physical hardware with:
#   libinput quirks list /dev/input/event*

[Yoga 83QR Internal I2C Keyboard]
MatchBus=i2c
MatchUdevType=keyboard
AttrKeyboardIntegration=internal
EOF
    chmod 0644 ${D}${sysconfdir}/libinput/local-overrides.quirks

    cat <<'EOF' > ${D}${sbindir}/sgl-input-probe
#!/bin/sh
# Read-only hardware diagnostic helper for Lenovo Yoga Slim 7x Gen 11 (83QR).
# Never writes to RTC, SDAM NVMEM, I2C slaves, or TLMM GPIO 65 (EC reset).
set -eu

PROBE_0X5B=0
DUMP_SDAM=0

for arg in "$@"; do
    case "$arg" in
        --probe-0x5b)
            PROBE_0X5B=1
            ;;
        --dump-sdam)
            DUMP_SDAM=1
            ;;
        -h|--help)
            cat <<'USAGE'
Usage: sgl-input-probe [--dump-sdam] [--probe-0x5b]

Read-only inspection of Yoga 83QR RTC/SDAM, input switches, privacy LED,
I2C HID devices, and undocumented i2c0@0x5b.

Options:
  --dump-sdam    Read-only hexdump of /sys/bus/nvmem/devices/*/nvmem
  --probe-0x5b   Run read-byte i2cdetect (-r) on bus 0 and a pure receive-byte
                 i2cget (-y 0 0x5b, no register address) if 0x5b is unbound
USAGE
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 2
            ;;
    esac
done

echo "=== PMK8850 RTC & host/time-sync fallback ==="
found_rtc=0
for rtc in /sys/class/rtc/rtc*; do
    [ -e "$rtc" ] || continue
    found_rtc=1
    name=$(cat "$rtc/name" 2>/dev/null || echo unknown)
    date=$(cat "$rtc/date" 2>/dev/null || echo unknown)
    time=$(cat "$rtc/time" 2>/dev/null || echo unknown)
    echo "$rtc: name=$name date=$date time=$time"
done
[ "$found_rtc" -eq 1 ] || echo "No /sys/class/rtc/rtc* device present"
if [ -f /var/lib/sgl-time/state ]; then
    echo "host/time-sync state: /var/lib/sgl-time/state present"
else
    echo "host/time-sync state: /var/lib/sgl-time/state not present"
fi

echo ""
echo "=== PMK8850 SDAM NVMEM (read-only) ==="
found_nvmem=0
for nv in /sys/bus/nvmem/devices/*; do
    [ -e "$nv" ] || continue
    found_nvmem=1
    echo "$nv (type=$(cat "$nv/type" 2>/dev/null || echo unknown))"
    if [ "$DUMP_SDAM" -eq 1 ] && [ -r "$nv/nvmem" ]; then
        echo "--- hexdump $nv/nvmem (note: pmk8850_sdam_2@0x48 is reboot_reason) ---"
        hexdump -C "$nv/nvmem" || true
    fi
done
[ "$found_nvmem" -eq 1 ] || echo "No /sys/bus/nvmem/devices/* entries present"

echo ""
echo "=== Input Devices & Privacy LED ==="
if [ -r /sys/class/leds/white:indicator/brightness ]; then
    br=$(cat /sys/class/leds/white:indicator/brightness 2>/dev/null || echo ?)
    max=$(cat /sys/class/leds/white:indicator/max_brightness 2>/dev/null || echo ?)
    echo "privacy_led (/sys/class/leds/white:indicator): brightness=$br/$max"
else
    echo "privacy_led (/sys/class/leds/white:indicator): not present"
fi

if [ -r /proc/bus/input/devices ]; then
    awk '/^N: Name=|^P: Phys=|^S: Sysfs=|^H: Handlers=|^B: SW=/ {print}' /proc/bus/input/devices
else
    echo "/proc/bus/input/devices not readable"
fi

echo ""
echo "=== I2C HID & i2c0@0x5b (read-only) ==="
for dev in 0-002c 0-003a 0-005b 8-0014; do
    p="/sys/bus/i2c/devices/$dev"
    if [ -e "$p" ]; then
        nm=$(cat "$p/name" 2>/dev/null || echo unknown)
        mod=$(cat "$p/modalias" 2>/dev/null || echo unknown)
        wake=$(cat "$p/power/wakeup" 2>/dev/null || echo n/a)
        echo "$dev: name=$nm modalias=$mod wakeup=$wake"
    else
        echo "$dev: not instantiated in sysfs"
    fi
done

if [ "$PROBE_0X5B" -eq 1 ]; then
    echo ""
    echo "=== Safe read-only probe of i2c0 / 0x5b ==="
    if [ ! -c /dev/i2c-0 ]; then
        echo "/dev/i2c-0 not found (requires CONFIG_I2C_CHARDEV=y and root)" >&2
        exit 1
    fi
    if ! command -v i2cdetect >/dev/null 2>&1 || ! command -v i2cget >/dev/null 2>&1; then
        echo "i2cdetect/i2cget not found (install i2c-tools)" >&2
        exit 1
    fi
    if [ -e /sys/bus/i2c/devices/0-005b/driver ] || [ -L /sys/bus/i2c/devices/0-005b/driver ]; then
        echo "Refusing raw probe: 0-005b already has a bound kernel driver" >&2
        exit 1
    fi
    echo "Running: i2cdetect -y -r 0 (SMBus read-byte mode only)"
    i2cdetect -y -r 0 || true
    echo "Running pure receive-byte read at 0x5b (i2cget -y 0 0x5b, zero write bytes):"
    val=$(i2cget -y 0 0x5b 2>/dev/null || echo "--")
    printf "  0x5b receive-byte: %s\n" "$val"
fi
EOF
    chmod 0755 ${D}${sbindir}/sgl-input-probe

    cat <<'EOF' > ${D}${datadir}/sgl-input/README.md
# Yoga 83QR Input, RTC/SDAM, Lid/Privacy & `i2c0@0x5b` Guide

Installed by `sgl-input-config` from `meta-sgl-lenovo-glymur`.

## Installed Configuration Files

| Path | Purpose |
| --- | --- |
| `/etc/systemd/logind.conf.d/90-sgl-yoga.conf` | Lid switch (`SW_LID`) & power key (`KEY_POWER`) policy |
| `/etc/udev/rules.d/90-sgl-input.rules` | Privacy LED (`white:indicator`) group access and I2C HID wakeup policy |
| `/etc/X11/xorg.conf.d/90-sgl-input.conf` | Xorg libinput defaults for `i2c0@0x2c`, `i2c0@0x3a`, `i2c8@0x14` |
| `/etc/libinput/local-overrides.quirks` | Marks DT I2C keyboard internal for Disable-While-Typing |
| `/usr/sbin/sgl-input-probe` | Read-only diagnostic and safe `i2c0@0x5b` / SDAM inspection tool |

## Hardware & Verification Policy

1. **PMK8850 RTC & SDAM NVMEM**:
   - Do **not** enable `allow-set-time`, `qcom,uefi-rtc-info`, or an unverified SDAM `nvmem-cells` offset on `&pmk8850_rtc`. Keep `host/time-sync` as the active writable-time persistence layer.
   - `pmk8850_sdam_2` (`nvram@7100`) currently defines only `reboot-reason@48` (`bits = <1 7>`). Inspect read-only on physical 83QR with `sgl-input-probe --dump-sdam` before assigning any 4-byte `offset` cell.
2. **Lid & Camera Privacy Switches**:
   - `switch-lid` (TLMM 92, `SW_LID`) and `switch-camera-privacy` (TLMM 99, `SW_CAMERA_LENS_COVER`) are exposed via `gpio-keys`; `privacy_led` (TLMM 111) is exposed at `/sys/class/leds/white:indicator`.
   - Verify `SW_LID` and `SW_CAMERA_LENS_COVER` events on physical 83QR with `evtest` before relying on `HandleLidSwitch=suspend` (Glymur DT lacks `x1e80100`'s `gpio71` `lid-pull-n-pins`).
3. **Undocumented `i2c0 @ 0x5b`**:
   - Kept unbound in DT. Use **only** read-only probing on physical 83QR (`sgl-input-probe --probe-0x5b`, which runs `i2cdetect -y -r 0` in read-byte mode and `i2cget -y 0 0x5b` with **no** register-address byte), never quick-write or register-addressed writes, and never touch TLMM GPIO 65 (EC reset).
EOF
    chmod 0644 ${D}${datadir}/sgl-input/README.md
}

FILES:${PN} = " \
    ${sysconfdir}/systemd/logind.conf.d/90-sgl-yoga.conf \
    ${sysconfdir}/udev/rules.d/90-sgl-input.rules \
    ${sysconfdir}/X11/xorg.conf.d/90-sgl-input.conf \
    ${sysconfdir}/libinput/local-overrides.quirks \
    ${sbindir}/sgl-input-probe \
    ${datadir}/sgl-input/README.md \
"

CONFFILES:${PN} = " \
    ${sysconfdir}/systemd/logind.conf.d/90-sgl-yoga.conf \
    ${sysconfdir}/udev/rules.d/90-sgl-input.rules \
    ${sysconfdir}/X11/xorg.conf.d/90-sgl-input.conf \
    ${sysconfdir}/libinput/local-overrides.quirks \
"
