# Dual-Slot A/B UEFI Boot, `QCOM_WDT` Watchdog Rollback & Recovery Architecture

This document describes the dual-slot A/B + Recovery EFI System Partition (ESP) layout, userspace boot confirmation guard, and `QCOM_WDT` hardware watchdog policy for **Space Grade Linux** on the **Lenovo Yoga Slim 7x Gen 11 (`83QR` / Snapdragon X2 Elite `X2E-80-100` Mahua 12-core)** (`feat/safety-dual-slot-efi-recovery`).

---

## 1. Why Dual-Slot A/B + Recovery Is Required

The baseline UEFI loader ([efi/probe.c](../efi/probe.c)) boots a single hard-coded payload triplet at the root of the ESP (`\SGL.EFI`, `\YOGA.DTB`, `\INITRD.GZ`). Replacing any of those three files in place creates a single-point boot brick risk when testing experimental kernels, device tree changes, or power/clock tuning.

Two platform constraints on the Yoga 83QR dictate how A/B state is stored and reset:

1. **No UEFI Runtime Variables (`CONFIG_CMDLINE_FORCE=y` + `efi=noruntime`):**
   [kernel/yoga83qr.cfg](../kernel/yoga83qr.cfg), [kernel/required-builtins.txt](../kernel/required-builtins.txt), and [scripts/hw-kernel.py](../scripts/hw-kernel.py) force `efi=noruntime` and keep `CONFIG_EFIVAR_FS` disabled. Linux cannot read or write `efivarfs`, so all A/B slot state and boot-try counters live on the FAT32 ESP itself (`\SGL\ABSTATE.BIN` and `\SGL\BOOT.CFG`) rather than in NVRAM EFI variables.
2. **Strict FAT32 Uppercase 8.3 Paths:**
   [scripts/fat32.py](../scripts/fat32.py) and [scripts/verify-iso](../scripts/verify-iso) support uppercase 8.3 filenames only (no VFAT long filenames). Every path under `\EFI\` and `\SGL\` uses strict uppercase 8.3 components.

---

## 2. ESP Directory Layout & State Contract

The ESP layout preserves Windows Boot Manager (`\EFI\Microsoft\Boot\bootmgfw.efi`) and isolates Space Grade Linux payloads into three independent slots:

```text
/EFI/
  SGL83QR/BOOTAA64.EFI        # Registered dual-boot UEFI loader
  BOOT/BOOTAA64.EFI           # Standalone USB/disk fallback only (never overwrites Windows)
/SGL/
  ABSTATE.BIN                 # 512-byte single-sector binary state (IEEE 802.3 CRC-32)
  ABSTATE.BAK                 # Pre-update backup of ABSTATE.BIN (written by boot-guard)
  BOOT.CFG                    # <= 512-byte human-readable ASCII key=value mirror
  boot-state.json             # Staging/host JSON state (managed by scripts/ab-efi-layout.py)
  SHA256.TXT                  # Top-level SHA-256 manifest of all tracked ESP files
  A/                          # Slot A (known-good baseline)
    SGL.EFI  YOGA.DTB  INITRD.GZ  SHA256.TXT
  B/                          # Slot B (experimental candidate)
    SGL.EFI  YOGA.DTB  INITRD.GZ  SHA256.TXT
  RECOV/                      # Slot R (read-only recovery fallback)
    SGL.EFI  YOGA.DTB  INITRD.GZ  SHA256.TXT
/loader/
  loader.conf                 # Default BLS entry + editor no
  entries/
    sgl-slot-a.conf           # BLS entry for /SGL/A/* (sgl.slot=A)
    sgl-slot-b.conf           # BLS entry for /SGL/B/* (sgl.slot=B)
    sgl-recovery.conf         # BLS entry for /SGL/RECOV/* (sgl.slot=R sgl.recovery=1 single)
```

### Binary State Record (`\SGL\ABSTATE.BIN`)

Defined in [efi/ab-boot.h](../efi/ab-boot.h) (`sgl_ab_state_t`, 512 bytes exact, `_Static_assert`-checked):

| Offset | Size | Field | Meaning |
| --- | ---: | --- | --- |
| `0` | 4 | `magic` | `0x414C4753` (`"SGLA"` little-endian) |
| `4` | 2 | `version` | Format version (`1`) |
| `6` | 2 | `struct_size` | `512` (single FAT32 sector) |
| `8` | 4 | `seq` | Monotonic update counter |
| `12` | 1 | `active_slot` | Preferred slot (`0=A`, `1=B`, `2=RECOV`) |
| `13` | 1 | `last_boot_slot` | Slot most recently handed to Linux (`0xFF=NONE`) |
| `14` | 1 | `oneshot_slot` | Next-boot override (`0..2`, or `0xFF=NONE`) |
| `15` | 1 | `boot_mode` | `0=NORMAL`, `1=RECOVERY`, `2=MENU` |
| `16` | 48 | `slots[0..2]` | 3 × 16-byte `sgl_ab_slot_info_t` (`priority`, `tries_remaining`, `successful`, `boot_attempts`, `last_error`, `hash_prefix[8]`) |
| `64` | 2 | `wdt_timeout_sec` | `QCOM_WDT` bite timeout (`<= 32`, default `30`) |
| `66` | 2 | `menu_timeout_sec` | UEFI menu wait in seconds (default `3`) |
| `68` | 4 | `flags` | `SGL_AB_FLAG_*` bitmask |
| `72` | 4 | `rollback_count` | Cumulative automatic/manual rollbacks |
| `76` | 432 | `reserved` | Zero-filled padding |
| `508` | 4 | `crc32` | IEEE 802.3 CRC-32 over bytes `0..507` |

An example configuration file is provided in [efi/ab-boot.conf.example](../efi/ab-boot.conf.example).

> [!NOTE]
> `efi/ab-boot.h` and `efi/ab-boot.conf.example` define the shared UEFI/userspace contract and reference `efi/ab-loader.c`. In the current branch, [efi/probe.c](../efi/probe.c) remains the existing diagnostic UEFI loader and `efi/ab-loader.c` has not yet been implemented or compiled into an `.efi` binary.

---

## 3. State Machine & Automatic Rollback Flow

```text
  [Slot A: good] ──stage-b (tries=N, 1..7)──> [Slot B: testing, ok=0, tries=N]
        ▲                                              │
        │                                     pre-boot decrement-try
        │                                              ▼
        │                              Boot Slot B with QCOM_WDT (<= 32s)
        │                                     │                  │
        │                       hang / panic / degraded       healthy
        │                       (reboot before confirm)          │
        │                                     │                  ▼
        └─── tries == 0 or bad SHA-256 ───────┘        sgl-boot-confirm
             (auto-rollback to A,                      (ok=1, tries=0, disarm/ping WDT)
              or to RECOV if A invalid)                          │
                                                                 ▼
                                                       promote (copies B -> A,
                                                        Slot A = good)
```

1. **Stage Slot B:** `scripts/ab-efi-layout.py stage-b` (or `sgl-slot-ctl stage B --apply`) validates Slot A integrity first, validates Slot B's `SGL.EFI` (`MZ` + `ARM\x64` PE32+ EFI stub), `YOGA.DTB` (`0xd00dfeed`), and `INITRD.GZ` (`0x1f8b08`), writes `SGL/B/SHA256.TXT`, records the first 8 bytes of `SGL.EFI` SHA-256 into `hash_prefix`, sets `tries_remaining` (`1..7`, default `3`) and `successful=0`, and points `loader.conf` / `ABSTATE.BIN` at Slot B.
2. **Pre-Boot Try Decrement:** Before transferring control to Linux, `decrement-try` (or `sgl_ab_begin_boot()` in [efi/ab-boot.h](../efi/ab-boot.h)) atomically decrements `tries_remaining` on the ESP. Because a panicked or watchdog-reset kernel never returns to UEFI, the try budget is consumed *before* Linux boots.
3. **Automatic Rollback on Boot Failure:**
   - If Slot B hangs, panics, or fails before confirmation, `QCOM_WDT` (or `panic=15`) resets the SoC.
   - Once `tries_remaining` reaches `0` (or if Slot B's payload fails SHA-256 / header verification), the next boot selection automatically rolls back to known-good Slot A (`rollback_count += 1`, `rollback_reason = "tries-exhausted"` or `"integrity-error"`), or to `\SGL\RECOV` (`SGL_SLOT_RECOVERY`) if Slot A is also unbootable.
4. **Post-Boot Confirmation & Promotion:**
   - [host/boot-guard/sgl-boot-confirm.service](../host/boot-guard/sgl-boot-confirm.service) runs [host/boot-guard/sgl-boot-confirm](../host/boot-guard/sgl-boot-confirm) after `local-fs.target`.
   - Confirmation aborts if `/` is read-only in `/proc/mounts`, if `systemd` reports `degraded` or any failed unit, if `ABSTATE.BIN` fails CRC-32, or if the booted slot's payloads fail magic/hash verification.
   - On success, `sgl-boot-confirm` marks `last_boot_slot` confirmed (`successful=1`, `tries_remaining=0`, `active_slot=last_boot_slot`) and pings or magic-closes (`'V'`) `/dev/watchdog0`.
   - `scripts/ab-efi-layout.py promote` then copies the verified Slot B payloads into Slot A and marks Slot A `good` and Slot B `promoted`.

---

## 4. `QCOM_WDT` Hardware Watchdog & Kernel Policy

In the upstream Linux v7.4 device tree ([glymur.dtsi](file:///wsl.localhost/FreeHand/home/freehand/sgl-swarm/upstream-ref/v7.4/arch/arm64/boot/dts/qcom/glymur.dtsi#L8183-L8188)), the APSS watchdog is:

- Node: `watchdog@17600000`
- `compatible = "qcom,apss-wdt-glymur", "qcom,kpss-wdt";`
- `reg = <0x0 0x17600000 0x0 0x1000>;`
- `clocks = <&sleep_clk>;`
- `interrupts = <GIC_SPI 0 IRQ_TYPE_EDGE_RISING>;`

In [hardware/glymur-lenovo-yoga-slim7x.dts](../hardware/glymur-lenovo-yoga-slim7x.dts), `sleep_clk` runs at `32000` Hz. Because `qcom,kpss-wdt` uses a 20-bit counter (`0xFFFFF`), the hard maximum bite timeout is `0xFFFFF / 32000 = 32` seconds (`SGL_QCOM_WDT_MAX_SEC = 32`). Both [scripts/ab-efi-layout.py](../scripts/ab-efi-layout.py) and [host/boot-guard/sgl-slot-ctl](../host/boot-guard/sgl-slot-ctl) reject any `wdt_timeout_sec > 32`.

[kernel/boot-guard.txt](../kernel/boot-guard.txt) documents the required built-in kernel options (loadable modules are forbidden on Yoga 83QR):

- `CONFIG_WATCHDOG=y`, `CONFIG_WATCHDOG_CORE=y`, `CONFIG_QCOM_WDT=y`
- `CONFIG_PSTORE=y`, `CONFIG_PSTORE_RAM=y` (for warm-reboot crash log retention instead of `PSTORE_EFI`)
- `CONFIG_PANIC_TIMEOUT=15` (coupled with generating a boot-guarded kernel config via `scripts/ab-efi-layout.py kconfig-apply` that replaces `panic=0` with `panic=15` in `CONFIG_CMDLINE`, while keeping baseline `kernel/yoga83qr.cfg` unchanged for `scripts/build-v1` and `scripts/hw-kernel.py`)
- `CONFIG_WATCHDOG_NOWAYOUT` unset by default so `sgl-boot-confirm` can disarm `/dev/watchdog0` with magic close `'V'` when `systemd` `RuntimeWatchdogSec` is not managing it.

Rootfs packaging is provided by [meta-sgl-lenovo-glymur/recipes-core/sgl-boot-guard/sgl-boot-guard_1.0.bb](../meta-sgl-lenovo-glymur/recipes-core/sgl-boot-guard/sgl-boot-guard_1.0.bb) and [kas/yoga-83qr-ab-recovery.yml](../kas/yoga-83qr-ab-recovery.yml).

---

## 5. Preserved Hardware & Safety Invariants

- **Unmodified Board DTS:** `hardware/glymur-lenovo-yoga-slim7x.dts` is unchanged.
- **EC Reset Line (`<65 1>`):** `validate_dtb()` in [scripts/ab-efi-layout.py](../scripts/ab-efi-layout.py) rejects any DTB that drops `gpio-reserved-ranges` `(65, 1)` on `/soc@0/pinctrl@f100000`.
- **Thermal Trip Ceiling (`<= 115000` mC):** `validate_dtb()` rejects any critical thermal trip above `115000` mC (115 C) or below `75000` mC.
- **Shared-Address & Regulator Sanity:** `validate_dtb()` rejects dual-enabled shared-address peripherals (e.g., shared GENI nodes) and out-of-range or inverted regulator microvolt constraints.
- **12-Core Mahua Topology:** With `--strict-mahua` (or `qcom,mahua` compatible), `validate_dtb()` requires 12 CPUs across `cluster0` and `cluster1` (`cpu@0..500`, `cpu@10000..10500`) with matching `reg` / `cpu-map` phandles and rejects phantom cluster 2 PMIC nodes (`pmic@3`, `pmic@8`, `pmic@9`).
- **Safe Mutation Gates:**
  - `scripts/ab-efi-layout.py` writes only to newly created or staged directories, uses atomic temp-file + `fsync` + `replace`, and rejects symlinks and `/dev/*` paths.
  - `host/boot-guard/sgl-slot-ctl` dry-runs all mutating commands by default, requires `--apply`, checks pinned `SGL83QR-ESP` partition geometry (`partition=1`, `start=2048`, `size=2097152` or `921600`) when auto-mounting, and writes SHA-256-verified backups before modifying the ESP.

---

## 6. Operator CLI & Staging Quickstart

Stage and exercise an offline ESP tree with [scripts/ab-efi-layout.py](../scripts/ab-efi-layout.py):

```sh
python3 scripts/ab-efi-layout.py kconfig-apply kernel/yoga83qr.cfg --output /tmp/yoga83qr-bootguard.cfg
python3 scripts/ab-efi-layout.py kconfig-check /tmp/yoga83qr-bootguard.cfg
python3 scripts/ab-efi-layout.py stage /tmp/esp-stage \
  --loader BOOTAA64.EFI --kernel SGL.EFI --dtb YOGA.DTB --initrd INITRD.GZ --strict-mahua
python3 scripts/ab-efi-layout.py stage-b /tmp/esp-stage \
  --kernel CAND.EFI --dtb CAND.DTB --initrd CAND.GZ --tries 3 --strict-mahua
python3 scripts/ab-efi-layout.py decrement-try /tmp/esp-stage --strict-mahua
python3 scripts/ab-efi-layout.py promote /tmp/esp-stage --strict-mahua
python3 scripts/ab-efi-layout.py verify /tmp/esp-stage --strict-mahua
```

On an installed target system, inspect and manage slots via [host/boot-guard/sgl-slot-ctl](../host/boot-guard/sgl-slot-ctl) (see also [host/boot-guard/README.md](../host/boot-guard/README.md)):

```sh
sgl-slot-ctl status
sgl-slot-ctl verify
sgl-slot-ctl wdt-check
sgl-slot-ctl stage B --kernel /path/SGL.EFI --dtb /path/YOGA.DTB --initrd /path/INITRD.GZ --tries 3
sgl-slot-ctl stage B --kernel /path/SGL.EFI --dtb /path/YOGA.DTB --initrd /path/INITRD.GZ --tries 3 --apply
sgl-slot-ctl wdt-set 30 --apply
sgl-slot-ctl rollback --apply
```

---

## 7. Verification Status

### Verified in Host / WSL Unit Tests

[tests/test_ab_efi.py](../tests/test_ab_efi.py) exercises the branch components inside isolated temporary directories using synthetic ARM64 PE32+ blobs, synthetic/`dtc`-compiled Mahua DTBs, gzipped initrds, and mocked `/proc/mounts`, `systemd` state, and watchdog files:

- **Passing (`AbEfiLayoutTests` & `BootGuardIntegrationTests`):**
  - `stage` (`standalone` and `dual-boot` profiles), `ABSTATE.BIN` IEEE 802.3 CRC-32 parity against `efi/ab-boot.h`, `stage-b` -> `decrement-try` -> automatic `tries-exhausted` rollback -> `promote` -> `rollback --to-recovery`, SHA-256/CRC-32/DTB tamper rejection, dual-enabled shared-address & regulator sanity rejection, `kconfig-apply` / `kconfig-check` validation, and `dtc`-compiled Mahua DTB validation (when `dtc` is on `PATH`).
  - POSIX `sh` execution of [host/boot-guard/sgl-slot-ctl](../host/boot-guard/sgl-slot-ctl) (`init-state`, `verify`, `wdt-set 33` rejection, dry-run vs `--apply` with verified backup creation, `stage B` priority lowering, healthy-slot-preserving `rollback`, `--to-recovery`, `status --json`, `wdt-check`) and [host/boot-guard/sgl-boot-confirm](../host/boot-guard/sgl-boot-confirm) (abort on `degraded` systemd, failed units, `ro` root mount, or `SGL.EFI` hash mismatch; confirm Slot B, update `ABSTATE.BIN` + `BOOT.CFG`, and write magic close `'V'` or `RuntimeWatchdogSec` ping to mock `/dev/watchdog0`).
  - Static C header/shell constant & packed struct layout parity verification across `efi/ab-boot.h`, `scripts/ab-efi-layout.py`, and `host/boot-guard/*`.
- **Skipped in WSL (`test_c_header_binary_layout_parity`):** Skipped when no C compiler (`cc`/`gcc`/`clang`) is installed in the WSL environment to compile the optional `efi/ab-boot.h` binary execution test.

### Not Verified on Physical Yoga 83QR Hardware

- End-to-end UEFI firmware boot via a compiled `efi/ab-loader.c` (`efi/ab-loader.c` does not yet exist in the repository, and no `.efi` loader binary was compiled or booted in QEMU or on hardware).
- Live `nvme0n1p1` (`SGL83QR-ESP`) mounting, dual-boot coexistence with Windows Boot Manager, and `efibootmgr` firmware registration.
- Physical `watchdog@17600000` (`QCOM_WDT`) 32-second hardware bite reset timing and `PSTORE_RAM` DRAM retention across warm/cold resets on the Yoga 83QR.
- Yocto/Kas image build of `kas/yoga-83qr-ab-recovery.yml` and `sgl-boot-guard_1.0.bb` on target hardware.
