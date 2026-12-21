# Space Grade Linux Xfce installer for Yoga 83QR

**Experimental whole-drive replacement for the 12-core X2E-80-100 only.** The [owner's hardware trial](HARDWARE-TRIAL.md) validated the v1.2 RAM rescue console, keyboard, checksum and shutdown. It did not test PCIe, NVMe, the display manager, firmware discovery of the internal EFI partition or an installed system. This page describes the v1.3 implementation. Treat a build as unverified until its own result record and checksums are available.

## December 21, 2026 build

The [build report](results/v13-build.json) identifies source `4cf27341638990ddcea238410e3c6d818ee6e196`. The WSL checks passed 88 tests and skipped three requiring older media. All 6,670 Yocto tasks succeeded, with 6,646 reused during final assembly. The Linux build completed at 2:29 PM EST on the ARM64 Ubuntu 26.04 WSL host, which is outside the release's validated host list.

The disposable installation and installed graphical login checks passed. Virtual firmware reached the EFI stub handoff message for ISO as optical, ISO as USB and IMG as USB. An independent Windows readback verified the 238 MiB ISO and 125 MiB raw image, EFI files, manual installer mode, and matching desktop and installed initramfs hashes. Rebuilding the ISO from the numbered raw image parts produced the same SHA-256.

| File | SHA-256 |
| --- | --- |
| SGL-83QR-v1.3-Xfce-installer.iso | `4d721c1786ea834a4c2b97660547eb9ca1bfc0eda57171689582cf0613c5c476` |
| SGL-83QR-v1.3-Xfce-installer.img | `d5beab20d75d29aa6232553a7fe562058872eee36289e32c051b024312668680` |

## What the installer provides

The USB starts a local text menu. The installed system is an AArch64 Space Grade Linux build with systemd, LXDM, Xorg, Xfce, a terminal and the local account `yoga`. LXDM owns tty1 and a text login remains on tty2. The display uses software rendering. No autologin or preset login password is configured. The operator sets both the desktop and administrator passwords locally.

This version has no dual boot, partition preservation, encryption, automatic rollback, signed update service or Space ROS tools. Treat it as an offline development system. Wi-Fi, Bluetooth, sound, graphics acceleration, charging, suspend, resume, thermal behavior and daily use still need validation. The build excludes private firmware. Keep the previous rescue USB and independent recovery media.

## Protection of the current system

A successful installation destroys **all partitions** on the selected SSD, including Windows, WSL, user data and OEM recovery. A failed installation can leave the machine unbootable. There is no automatic restore. Preserve independent backups of personal files, the WSL environment, private firmware and any recovery keys. Verify that the backup can be read elsewhere and that the recovery media boots. Check AC power. Keep keys, credentials and hardware identifiers out of Git.

For a first hardware inspection, power off from the menu without starting installation. Visibility of the correct model, capacity, partition table and keyboard input must be checked before considering a separate decision to erase anything. The target is never inferred from a user-provided path.

- The installer verifies payload checksums, the supplied Mahua description, the 12 CPU nodes, firmware product name and the presence of one non-removable NVMe namespace under the onboard PCIe5 controller. Missing identification, a conflicting disk, incompatible sectors, holders, swaps or a mounted partition stop selection.
- The menu holds the SSD read-only. Installation requires a deliberate selection, written backup acknowledgement and a final phrase naming the device with a fresh challenge. There is no timeout that defaults to installation. Identity is checked again before partitioning.
- The new GPT contains a 1 GiB FAT32 EFI system partition and a writable ext4 root using the remaining space. The installer reads back the filesystem, runs filesystem checks, expands the root, sets up local accounts and verifies the EFI files. It uses the ARM64 fallback path `EFI/BOOT/BOOTAA64.EFI`. It does not write UEFI boot variables. An internal firmware boot entry may still be necessary.
- The installed initramfs checks the GPT partition name, parent device, filesystem and installed marker before mounting read-write and starting systemd. It never invokes the installer.

## Reproduction and validation

Use the existing unprivileged ARM64 Linux ext4 builder from [v1](V1.md) and [v1.2](V1.2.md), including the verified v1.2 artifacts, kernel sources, build environment and virtual firmware. The installer requires at least 14 GiB free **after** the desktop has built. Use a clean checkout on a native Linux filesystem or the hash-checked Windows staging copy. From the repository root in the normal Linux account run

```sh
bash scripts/next-wsl installer
```

This build command creates files in the project and Linux build directories. It has no host disk installation step. A single installer run may queue behind a desktop build. The optional `desktop` stage compiles only the two Yocto payloads. The installer stage uses the same cache and runs these additional checks.

1. Verify the desktop filesystem, installer tools, pinned loader, board description and kernel inputs. Build separate Yoga PCIe/NVMe and virtual virtio kernels.
2. Start an isolated QEMU guest with no network and one disposable 16 GiB sparse file. Only its private VM archive permits automation. Require a blank virtio disk, successful installation and clean shutdown.
3. Retrieve and compare the kernel and installed initramfs from the virtual EFI partition. Boot those files against the installed root. Require systemd multi-user and graphical targets, the LXDM service and greeter, Xorg and its display socket. This checks startup. It does not type user passwords or verify an interactive Xfce session.
4. Package the separate hardware archive in manual mode. Audit the boot files and hybrid ISO. Test optical and USB boot with ARM64 virtual firmware through the EFI stub. This firmware test stops before the Yoga kernel runs on emulated hardware.

A successful run exports `SGL-83QR-v1.3-Xfce-installer.iso`, a corresponding raw `.img`, both SHA-256 files and `installer-results.json` under a new `work/installer-*` directory. The report identifies the source commit and the hardware test status. No raw guest disk, password or system log is included. A passing virtual test cannot establish physical compatibility.

## Restoring an archived build

Use an image branch that includes the numbered raw image parts and the matching report under `artifacts/`. In an empty output directory, run `python3 /path/to/repo/scripts/restore-installer.py` to reconstruct the ISO and SHA-256 file. Add `--img` for the raw USB image. The helper verifies both recorded test results, the raw image hash and the hash of the reconstructed ISO. It refuses to replace existing files. The development branch contains the tools and source code only.
