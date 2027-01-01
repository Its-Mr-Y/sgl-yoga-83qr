# SGL 83QR v2.2.5-deep-fastboot Real-Silicon Deep-Idle Power Results

Measured on physical **Lenovo Yoga Slim 7x Gen 11 (`83QR`, X2E-80-100 Mahua, 12-core, 32 GiB LPDDR5X)** on 2027-01-01 (OLED @ 19% brightness).

## Measured Idle Power Progression (Real Silicon)

| Stage | Idle Draw | Est. Runtime (70 Wh) | What Changed |
| --- | ---: | ---: | --- |
| `v2.2.4-audio` baseline (`*_ignore_unused` set) | `6.02 W` | `~11h 38m` | Unused clocks/PDs kept on; `sgl-power` unmanaged |
| `v2.2.4-deep-usb` unmanaged (`*_ignore_unused` dropped) | `5.37 W` | `~13h 02m` | `clk: Disabling unused clocks` + `PM: genpd: Disabling unused power domains` powered off Video, EVA, Camera ISP, USB4, UFS, unused PCIe, GPU `gx`, and LPASS `lmx`/`lcx`; survived 30s `regulator_init_complete` cleanly |
| + `sgl-power ultra-battery` | `4.87–5.08 W` | `~14h 22m` | CPUs scaled to `355 MHz` (`powersave`), PCIe & NVMe runtime PM `auto` |
| + USB `xhci-hcd.4/5/6` runtime PM `auto` | **`4.67–4.70 W`** | **`~15h 00m`** | **-1.35 W (-22.4%)** vs baseline; all 4 WSA8845 speakers, 4-DMIC, Hexagon NPU, GPU, OLED, and Wi-Fi 7 verified healthy |

## Honest Hardware Limitation Recorded: Kernel `s2idle` (`freeze`)

- Hardware lid switch (`gpio-keys`, TLMM GPIO 92, `wakeup=enabled`) works cleanly and reports open/close events to both `systemd-logind` and Hyprland (`switch:on:gpio-keys` / `switch:off:gpio-keys`).
- However, writing `freeze` to `/sys/power/state` (`s2idle`) on Linux `7.4.0` Glymur triggered a reset/poweroff rather than resuming cleanly.
- **Mitigation deployed:** Keep `HandleLidSwitch=ignore` in `logind` and bind Hyprland `switch:on:gpio-keys` to OLED `dpms off` + `swaylock` (instant 0.1s wake on lid open, zero lost sessions).

## Verified Artifacts (NOT committed to Git)

- `SGL-v2.2.4-deep-usb.EFI`: `41859584` bytes, SHA-256 `4d7109f87c48ba5cf66e20a4c6a73d048c0f1e6d41068982888b66144a2ea3c0` (USB silicon trial)
- `SGL-v2.2.5-deep-fastboot.EFI`: `41859584` bytes, SHA-256 `c1606f3e941dced06f7f41659f1b5479c5d42a7815b007ec59869b8cf5b3a9b2` (quiet fastboot + `workqueue.power_efficient=1`)
