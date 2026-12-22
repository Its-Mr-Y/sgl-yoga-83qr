# Hardware kernel for the installed v1.8 system

**Built and tested in QEMU only. Not installed or booted on the Yoga.**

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
| Any of the new drivers on the Yoga | **Untested** |

The VM uses a separate kernel with the same added drivers. It cannot exercise Bluetooth, the battery, CPU scaling, the clock or the third USB port.

## Before installing

The EFI partition has one boot entry and no menu, so a bad kernel leaves no way to select the old one. Keep the v1.8 installer USB or other recovery media at hand, and back up `SGL.EFI`, `YOGA.DTB` and `INITRD.GZ` first. Replace all three together. Copy the `qca` files to `/usr/lib/firmware/qca` on the installed root too, since Bluetooth reloads them after boot. Using Bluetooth also needs BlueZ, which SGL does not include yet.
