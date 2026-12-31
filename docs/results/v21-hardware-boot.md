# SGL 83QR v2.1 Hardware Boot Record (All PRs `#3`–`#16`)

- **Date:** 2026-12-31
- **Target:** Lenovo Yoga Slim 7x Gen 11 (`83QR`, Qualcomm Snapdragon X2 Elite `X2E-80-100` Mahua, 12 cores, 32 GB LPDDR5X)
- **Running kernel:** `Linux yoga-83qr 7.4.0 #3 SMP PREEMPT_DYNAMIC Thu Dec 31 07:40:00 UTC 2026 aarch64 GNU/Linux`
- **Build manifest:** `docs/results/v21-build.json`

## Verified Artifact Checksums

| File | Size | SHA-256 |
|---|---:|---|
| `EFI/BOOT/BOOTAA64.EFI` | 57,691 B | `2996321b1d2749a561e32b020c6efbb2e377347ab936c87c71a3f695edd70715` |
| `SGL.EFI` (v2.1) | 41,773,568 B | `914dda75e0721fea73b0cb12b45ddd8d98c70801605c6ccf25e97483525146e2` |
| `YOGA.DTB` (v2.1 Super-DTB) | 199,099 B | `b48f6f224882ae94e6549eae4cbb35a1458669b410c45b71e336b509aae9f42e` |
| `INITRD.GZ` | 14,587,255 B | `f3947075f717da33512ebc5832d237b755cfe438c598034ee79cf5e93b8b95cf` |
| `SGL-83QR-v2.1-ALL-PRs.iso` | 171,966,464 B | `a5188c49027815c61649745c1cfbc25487f41d4b45951ac570d4cd47dc6b1f51` |
| `SGL-83QR-v2.1-ALL-PRs.img` | 101,711,872 B | `ba4d5de100979550e732383bb810918996ef39b636c45fce2e85cd40815f913a` |

## Real-Silicon & QEMU Bugs Caught and Fixed in v2.1

1. **`zram.num_devices=0` cmdline guard (caught by QEMU LUKS2 VM):** `CONFIG_ZRAM=y` auto-creates `/sys/block/zram0` before `/init` runs, tripping `luks-disk-init`'s `fixed_disks 1` check (`SGL-83QR: DISK-FAIL selection`). Adding `zram.num_devices=0` preserves unmodified `INITRD.GZ` compatibility while `sgl-mem-tune` hot-adds `zram0` on demand via `/sys/class/zram-control/hot_add`.
2. **UCSI Type-C PPM init unblock (caught on physical Yoga):** `CONFIG_USB_DWC3_HOST=y` (`CONFIG_USB_GADGET=n`) compiles out `dwc3_drd_init()`, causing `fwnode_usb_role_switch_get()` to return `-EPROBE_DEFER` until `ucsi_init_work()` aborts. Deleting `usb-role-switch` and setting `dr_mode = "host"` on `usb_0..2` (`scripts/mahua.py:adapt(..., host_only_usb=True)` + PR `#7`/`#16` overlays) resolved this cleanly: `ucsi_glink.pmic_glink_ucsi: PPM init succeeded after 3 attempts` on real silicon, bringing up `/sys/class/typec/port0`, `port0-partner`, `port1`, and `port2`.
3. **Qualcomm NoC `sync_state()` unblock (caught on physical Yoga):** `CONFIG_CRYPTO_DEV_QCE` is marked `BROKEN` in Linux 7.4; explicitly disabling `&crypto` (`1dfa000.crypto`) and `&cryptobam` in `yoga-83qr-flight-telemetry.dtso` cleared all pending `qnoc-glymur` interconnect `sync_state()` stalls.
4. **UCSI PPM error code logging:** Added `kernel/patches/0005-ucsi-ppm-init-error-code-diagnostic.patch` so `ucsi_init_work()` prints `(%pe)` if PPM init ever fails.

## Live Hardware-Verified Subsystems on Physical Yoga 83QR

- **Boot & Storage:** LUKS2 encrypted root (`/dev/nvme0n1p2`) unlocked cleanly via both USB and promoted internal ESP (`/dev/nvme0n1p1`, previous files backed up in `PREV/`, `GOOD/` and `V18BACK/` untouched); USB 3.1 Enhanced SuperSpeed xHCI buses 1–6 active.
- **Lenovo Yoga EC (`9-0070` / patch `0003`):** `yoga_slim7x_ec` (`hwmon81`), `platform::kbd_backlight`, `platform::micmute`, and `Lenovo Yoga Slim 7x hotkeys` (`input0`) probed cleanly.
- **Display & USB-C Type-C:** `card1-eDP-1` (`1920x1200`), `card1-DP-1` (`af54000`), `card1-DP-2` (`af5c000`), `card1-DP-3` (`af64000`), `pmic_glink.altmode.0`, and UCSI `port0`–`port2` + `port0-partner` active (`sgl-usbc-diag`: `OK=19`).
- **Power, Memory, Clocks & Wireless:** 83 live `hwmon` sensors, `qcom_stats` DDR OPPs `200–4761 MHz` + `soccp` sleep counters, 12-core Mahua scaling (`355 MHz–3.42 GHz` / `355 MHz–4.03 GHz`), MGLRU `0x0003`, THP, ASPM runtime policies, `zram-control`, `watchdog0`, `rtc0` (`rtc-pm8xxx`), WCN7850 Wi-Fi 7 (`wlP4p1s0`) + Bluetooth (`hci0`).
- **Telemetry & Crypto:** CoreSight `stm0`, `tmc_etr0/1`, `tmc_etf0`, `funnel0..2`, `replicator0..2`, EDAC MC v3.0.0, ARMv8 Crypto Extensions (`xts-aes-ce`, `gcm-aes-ce`, `ccm-aes-ce`, `cbc-aes-ce`), `PREEMPT_DYNAMIC`.
- **Userspace:** All PR `#3`–`#16` host CLI tools, speaker-safe ALSA UCM2 configs, optional `.dtbo` overlays, and staged systemd/udev units installed to `/usr/local/bin`, `/usr/share/alsa/ucm2`, and `/usr/local/share/sgl-v2`.

## Remaining Unverified / Firmware-Gated Items (Future v2.2+)

- **External USB-C dock / multi-monitor hotplug:** DRM `DP-1..3`, `pmic_glink.altmode`, and UCSI `port0..2` are online, but physical monitor output over a USB-C dock has not yet been tested.
- **Proprietary Qualcomm firmware blobs (not shipped in Git):**
  - 3D Adreno X2-85 GPU (`3d00000.gpu` is bound and retrying) requires `qcom/gen80100_sqe.fw` (+ GMU firmware) under `/usr/lib/firmware/qcom/`.
  - Internal speakers (`adsp` / WSA8845) and Compute DSP (`cdsp` / FastRPC) require `qcom/glymur/LENOVO/83QR/qcadsp8480.mbn` and `qccdsp8480.mbn`.
- **Deepest SoC idle (`AOSD`/`CXSD`):** `clk_ignore_unused pd_ignore_unused regulator_ignore_unused` remain enabled in the v2.1 cmdline for boot reliability; staged removal + remaining unprobed AV1E/EVA/CAM clock controllers are deferred to v2.2.
- **Opt-in experimental overlays:** `gpu-oc-exp`, `thermal-headroom`, `nvme-perf`, `bwmon-max-floor`, and `blackbox-ramoops` remain opt-in `.dtbo` files (confirmed via live `/proc/iomem` that `0x94000000` sits inside `93f00000-a8efffff : System RAM`).
