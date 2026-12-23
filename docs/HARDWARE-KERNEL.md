# Hardware kernel for the installed v1.8 system

**Installed on the Yoga and booted from the encrypted SSD on December 22, 2026.** See [results on the Yoga](#results-on-the-yoga).

On December 22, 2026 the encrypted v1.8 system booted from the Yoga's internal SSD to Xfce. A read-only check found the touchpad, keyboard, NVMe and Wi-Fi hardware working. Sound, battery, backlight, Bluetooth, GPU acceleration, USB storage, CPU frequency scaling and the hardware clock had no driver in the v1.8 kernel.

## What this build adds

- **[Drivers](../kernel/hardware.txt):** USB storage with exFAT and NTFS, CPU frequency scaling, clock, watchdog, Bluetooth, and battery and USB-C status through the SOCCP. All are built in.
- **Device tree:** one property. `pmic@b` (SMB2370) is enabled. It was disabled while its USB repeater was enabled, which left the third USB controller waiting for its PHY.
- **Early unlock:** the v1.8 `luks-disk-init` required the SSD to be the only disk. With USB storage built in, an attached USB drive made it power off, either before the unlock or straight after it. It now ignores disks on a USB bus. A second internal disk is still refused.
- **Bluetooth firmware** in the early boot archive, at the linux-firmware revision already used for Wi-Fi. It is not in Git.

Display, backlight, GPU and sound are left out. A display driver failure could hide the unlock prompt, so they need a separate trial. PCIe6 stays disabled.

## Build

```sh
python3 -B scripts/hw-kernel.py luks.config yoga
python3 -B scripts/hw-kernel.py luks.config vm
python3 -B scripts/hw-boot.py V18_BOOT_FILES QCA_FIRMWARE OUT
python3 -B scripts/test-hw-vm.py VM_IMAGE V18_INITRD NEW_INITRD
```

`luks.config` is the v1.8 config. The running v1.8 kernel provides the same file as `/proc/config.gz`. Inputs are checked against the [v1.8 record](results/v18-build.json).

## Results

See the [build record](results/hw-build.json).

| Check | Result |
| --- | --- |
| Config keeps every v1.8 built-in and the exact command line | Pass |
| Device tree differs from v1.8 by one property | Pass |
| VM: v1.8 unlock script with USB drives attached | Fails as expected (`DISK-FAIL mapping`) |
| VM: new script with USB drives, reading files over usb-storage and UAS | Pass |
| VM: new script without USB drives | Pass |
| Virtual UEFI loads the Yoga kernel, board and initramfs up to `ExitBootServices` | Pass |

The VM uses a separate kernel with the same added drivers. It cannot exercise Bluetooth, the battery, CPU scaling, the clock or the third USB port.

## Results on the Yoga

First boot, checked about four minutes after startup. No failed units and no deferred devices.

| Item | Result |
| --- | --- |
| Encrypted unlock, desktop, Wi-Fi interface | Works |
| Battery | Works while discharging: charge, power, temperature, cycle count. Charging was later detected, at about 35 W |
| CPU frequency scaling | Works. Both clusters reached their maximum (3.42 and 4.03 GHz) under a short load |
| Bluetooth | Controller starts, loads firmware early and again from the installed root, and powers on. A scan returned no devices, which is inconclusive. Pairing not tested |
| Third USB controller | Works. A later test read from a USB stick behind a hub |
| USB storage | Works. A later test detected a 16 GB stick and read 64 MB from it |
| Hardware clock | Runs but reads 1970, because it is read-only and no offset is stored. SGL has no NTP client, so the system started at May 29, 2025. [Time sync](../host/time-sync/README.md) was added afterwards, and a restart confirmed that it restores the date |
| USB-C status (UCSI) | **Fails:** `PPM init failed`. No Type-C ports are reported |
| Dell WD19 dock (tested later) | USB hubs and a Logitech receiver work. Ethernet and audio have no driver |
| `adsp`, `cdsp` | Offline as expected without their firmware |

## Second build: dock, display and sound

`kernel/hardware.txt` now also builds Realtek USB Ethernet, USB audio, the MSM display driver, backlight and the internal audio drivers. The command line, device tree and initramfs are unchanged, so only `SGL.EFI` differs.

First trial on December 22, 2026: the system booted and unlocked, but the built-in panel stayed black. eDP link training failed (`max v_level reached`, `phy poweron failed --> -110`).

`kernel/patches` holds the fix, the version 2 [Glymur eDP PHY series](https://lore.kernel.org/linux-arm-msm/20261207-glymur-edp-phy-v2-0-8248f71f56d2@oss.qualcomm.com/), which was not merged upstream at the time. Second trial, booted from a USB stick: the panel works through `msmdrmfb`, no link training errors were logged and `dp_aux_backlight` appears.

| Item | State in the second trial |
| --- | --- |
| Built-in display | Works |
| Brightness keys | Work with Fn after adding [a shortcut](../host/brightness/README.md) |
| Volume keys | Not captured. No sound card yet |
| Dock Ethernet and USB audio | Not yet tested |
| GPU acceleration | No firmware or userspace |
| Internal audio | No sound card. Needs DSP firmware |
| Installed on the boot partition | Yes, on December 22. The next normal boot showed the panel with no link training errors |

The VM unlock tests pass but exercise none of the new hardware. To recover from a bad kernel, use the files on the `images/sgl-83qr-recovery` branch. Booting them from a USB stick worked. `host/bootlog` saves each boot's logs to disk.

## Open graphics issues

**Unresolved.** The black panel is worked around, not settled: the fix depends on patches that were not merged upstream.

- The first display-driver build left the panel black from before the passphrase prompt. The system was still booting and accepting the passphrase.
- Drop `kernel/patches` only once a kernel release contains the eDP PHY series, then retest.
- No GPU acceleration: `gen80100_sqe.fw` is not installed and SGL has no graphics libraries for it.
- External displays have not been tested.

## Next kernel build

The forced command line has `earlycon=efifb keep_bootcon`, so the EFI boot console stays active and draws kernel messages over the desktop. [Console settings](../host/console/README.md) hide them on the installed system.

- Drop `earlycon=efifb` and `keep_bootcon` from the normal boot.
- Keep them in a separate debug build.
- Before installing the normal build, check that the unlock prompt still appears without them.

## Before installing

The EFI partition has one boot entry and no menu, so a bad kernel leaves no way to select the old one. Keep the v1.8 installer USB or other recovery media at hand, and back up `SGL.EFI`, `YOGA.DTB` and `INITRD.GZ` first. Replace all three together. Copy the `qca` files to `/usr/lib/firmware/qca` on the installed root too, since Bluetooth reloads them after boot. Using Bluetooth also needs BlueZ, which SGL does not include yet.
