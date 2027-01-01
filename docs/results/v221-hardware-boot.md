# SGL 83QR v2.2.1-fastboot Real-Silicon Hardware Verification

Verified on physical **Lenovo Yoga Slim 7x Gen 11 (`83QR`, X2E-80-100 Mahua, 12-core, 32 GiB LPDDR5X)** on 2027-01-01.

## Measured Boot & Power Improvements (Real Silicon)

| Metric | v2.2-safe Baseline | v2.2.1-fastboot + BOOTAA64-fast | Delta |
| --- | ---: | ---: | ---: |
| UEFI loader stalls (`BOOTAA64.EFI`) | `15.0s` (3x 5s `BS->Stall`) | `0.0s` | **-15.0s** |
| Kernel to `/init` (`dmesg`) | `9.43s` | **`2.10s`** | **-7.33s (4.5x faster)** |
| Userspace boot (`systemd`) | `18.54s` (`NetworkManager-wait-online`) | **`0.72s`** | **-17.82s (26x faster)** |
| Idle battery draw (`qcom-battmgr-bat`) | `~6.0 W` | **`5.42 W` (`~12h 38m` @ 97%)** | **-0.6 W** |
| Shutdown stop timeout | `90s` default / `30s` DM | **`5s` system / `3s` user / `4s` DM** | Fast clean poweroff |

## Key Hardware Fixes Captured in This PR

1. **Cleared `gcc-glymur` & `qcom-rpmhpd` `sync_state()` stalls:**
   - Enabled `CONFIG_CLK_GLYMUR_CAMCC=y` and `CONFIG_CLK_GLYMUR_EVACC=y` in `kernel/battery-pm.txt`.
   - Added `disable_undriven_av1ecc=True` option in `scripts/mahua.py` (`&av1ecc { status = "disabled"; };`) because Linux v7.4 ships no Glymur AV1ECC driver.
   - Verified in `dmesg` on `v2.2.1-fastboot`: `15220000`, `abf0000`, `ade0000`, and `18900000.rsc:power-controller` `sync_state()` stalls are all gone.
2. **Quiet fastboot kernel cmdline with native UTF-8 VT:**
   - Dropped `loglevel=7`, `ignore_loglevel`, `earlycon=efifb`, `keep_bootcon`, `efi=...,debug`, and `systemd.log_target=console`.
   - Added `quiet loglevel=3 vt.default_utf8=1 efi=noruntime systemd.show_status=auto` while keeping `zram.num_devices=0`, `clk_ignore_unused pd_ignore_unused regulator_ignore_unused`, `pcie_aspm.policy=powersupersave`, and `nvme_core.default_ps_max_latency_us=5500`.
3. **Real-silicon `host/power/sgl-power` bug fixes:**
   - Replaced `%.*f` with BusyBox-compatible `"%." p "f"` in `fmt_scaled()`.
   - Ignored UCSI `power_supply` nodes with `online=1` and `status=Not charging`/`Discharging` in `detect_power_source()` so battery operation is not misdetected as AC.
   - Defaulted Wi-Fi `power_save` to `off` (opt-in via `SGL_POWER_WIFI_PS=on`) because Qualcomm `ath12k` Wi-Fi 7 stalled packets after AP roams with `power_save=on`.

## Verified Artifacts (NOT committed to Git)

- `SGL-v2.2.1-fastboot.EFI`: `41859584` bytes, SHA-256 `178ebf20772054c578f7e0ab9100c1a99afb986f5af3b707f7d6e2428253a9bc`
- `YOGA.DTB`: `199123` bytes, SHA-256 `802c6b2fa9ba9ad5dfc965f0d456a577e4a59c1f14f454c209d2a283d3b8bc3e`
- `BOOTAA64-fast.EFI`: `57691` bytes, SHA-256 `9da70b4cbd52748278071153c5018bb1bbf0f4b1f5794a0b54ac69d7b1b7c3ae` (QEMU `QEMU_EFI.fd` + Yoga 83QR verified; original backed up at `/EFI/BOOT/BOOTAA64.ORIG`)

## Still Pending Hardware Tests

- **Deep idle (`cxsd`/`aosd` > 0):** `v2.2.1-fastboot` retains `*_ignore_unused`; dropping those flags is staged in a separate USB-only experimental kernel (`SGL-v2.2.1-deep-usb.EFI`) to verify panel/rail safety before touching internal NVMe.
- **Internal speakers, mic & Hexagon NPU:** Awaiting locally extracted Lenovo OEM-signed `qcadsp8480.mbn` + `adsp_dtbs.elf` and `qccdsp8480.mbn` + `cdsp_dtbs.elf` (never committed to Git).
