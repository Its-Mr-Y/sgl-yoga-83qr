# Dual-slot A/B boot guard and `QCOM_WDT` operator CLI

Userspace boot confirmation and slot administration for Space Grade Linux on the Lenovo Yoga Slim 7x Gen 11 (`83QR` / Mahua 12-core).

Because the Yoga 83QR kernel builds with `CONFIG_CMDLINE_FORCE=y` and `efi=noruntime` (`efivarfs` disabled), A/B slot state and try counters live on the EFI System Partition in `\SGL\ABSTATE.BIN` (512-byte single-sector binary struct with IEEE 802.3 CRC-32, defined in [efi/ab-boot.h](../../efi/ab-boot.h)) alongside a human-readable `\SGL\BOOT.CFG` mirror.

| File | Installed as |
| --- | --- |
| `sgl-boot-confirm` | `/usr/local/sbin/sgl-boot-confirm` (`0755`) |
| `sgl-boot-confirm.service` | `/etc/systemd/system/sgl-boot-confirm.service` (`0644`), enabled |
| `sgl-slot-ctl` | `/usr/local/sbin/sgl-slot-ctl` (`0755`) |

## How confirmation and `QCOM_WDT` work

1. Before handing off to Linux, the UEFI loader decrements `tries_remaining` for any unconfirmed trial slot (`successful == 0`) in `\SGL\ABSTATE.BIN`.
2. After boot, `sgl-boot-confirm.service` runs `sgl-boot-confirm`, which verifies:
   - `/` is mounted read-write (`rw`) in `/proc/mounts`.
   - `systemd` is healthy (`is-system-running` reports `running`, or `starting` with zero failed units; `degraded` or failed units abort confirmation).
   - The booted slot's files on the ESP (`SGL.EFI` `MZ`, `YOGA.DTB` `0xd00dfeed`, `INITRD.GZ` `0x1f8b08`) match `slots[last_boot_slot].hash_prefix` in `ABSTATE.BIN` and `<slot>/SHA256.TXT` (when present).
3. On success, `sgl-boot-confirm` marks `last_boot_slot` confirmed (`successful=1`, `tries_remaining=0`, `active_slot=last_boot_slot`), updates `ABSTATE.BIN` + `BOOT.CFG` atomically (`*.TMP` -> `sync` -> `mv`), and refreshes (and magic-closes `'V'` when not owned by `systemd` `RuntimeWatchdogSec`) `/dev/watchdog0`.
4. `QCOM_WDT` (`watchdog@17600000`, `"qcom,apss-wdt-glymur"`, 20-bit counter on 32 kHz `sleep_clk`) has a hard maximum bite timeout of **32 seconds** (`0xFFFFF / 32000`). Both `sgl-boot-confirm` and `sgl-slot-ctl wdt-set` enforce `wdt_timeout_sec <= 32`.

## Operator CLI (`sgl-slot-ctl`)

Mutating commands dry-run by default and require `--apply`. Before writing to the ESP, `--apply` checks pinned ESP partition geometry (if unmounted) and creates a SHA-256-verified backup under `/var/lib/sgl-boot-guard/` (plus `ABSTATE.BAK` on the ESP). Windows Boot Manager (`\EFI\Microsoft\Boot\bootmgfw.efi`) is never touched.

```sh
sgl-slot-ctl status
sgl-slot-ctl verify
sgl-slot-ctl stage B --kernel /path/SGL.EFI --dtb /path/YOGA.DTB --initrd /path/INITRD.GZ --tries 3
sgl-slot-ctl stage B --kernel /path/SGL.EFI --dtb /path/YOGA.DTB --initrd /path/INITRD.GZ --tries 3 --apply
sgl-slot-ctl oneshot B --apply
sgl-slot-ctl wdt-set 30 --apply
sgl-slot-ctl rollback --apply
sgl-slot-ctl rollback --to-recovery --apply
sgl-slot-ctl confirm --check-only
```

## Verification status

- **Verified in WSL/host environment:** POSIX `sh` syntax checks, `ABSTATE.BIN` binary layout & IEEE 802.3 CRC-32 parity against `efi/ab-boot.h`, `BOOT.CFG` sync, dry-run vs `--apply` safety gates, mock `systemd` degraded/running/starting health checks, payload header/hash mismatch rejection, and mock `QCOM_WDT` refresh/disarm transitions.
- **Not yet verified on physical hardware:** Live execution on the Yoga 83QR (`nvme0n1p1` `SGL83QR-ESP`, `watchdog@17600000` hardware reset/bite timing, and `ab-loader.c` -> Linux -> `sgl-boot-confirm` end-to-end trial rollback).
