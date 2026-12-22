# Space Grade Linux for Yoga Slim 7x Gen 11 (83QR)

**December 22, 2026:** the encrypted v1.8 system boots from the internal SSD to Xfce. The [hardware kernel](docs/HARDWARE-KERNEL.md) adds USB storage, Bluetooth, battery and CPU scaling drivers. It boots on the Yoga with working battery status and CPU scaling. USB-C status and the clock still need work.

The experimental [v1.8 LUKS2 installer](docs/LUKS-XFCE.md) encrypts the installed system and home directories. Its **T** option tests a disposable volume in memory. **I** starts the whole-drive installation dialogue. The earlier v1.7 installer creates an unencrypted filesystem.

The owner reported a successful [v1.8 RAM encryption trial](docs/HARDWARE-TRIAL.md#v18-on-the-physical-yoga) and internet access over Wi-Fi in SGL. See the [manual installation and first boot guide](docs/LUKS-XFCE.md#manual-installation-and-first-boot).

## December 21, 2026 build results

| File | Verified in the lab | Still to verify on the Yoga |
| --- | --- | --- |
| [SGL-83QR-v1.6-Xfce-wifi-live.iso](docs/results/v16-build.json) | RAM desktop, NetworkManager, nmcli, LXDM and virtual EFI handoff | Image-specific Wi-Fi checks and display stability |
| [SGL-83QR-v1.7-Xfce-full-ERASE-SSD.iso](docs/results/v17-build.json) | Disposable disk installation, EFI file readback, VM disk boot, NetworkManager, graphical login and virtual EFI handoff | Wi-Fi and SSD together, interactive setup and internal UEFI boot |
| [SGL-83QR-v1.8-Xfce-LUKS2-ERASE-SSD.iso](docs/results/v18-build.json) | RAM trial with blank disk preserved, LUKS2 installation, EFI file readback, cold VM unlock, NetworkManager, graphical login and virtual EFI handoff | Internal UEFI boot, installed unlock and Wi-Fi after installation |

The linked reports include SHA-256 hashes. The ISO files contain device firmware and are stored outside this repository. Keep an off-device copy. The first hardware check uses the **v1.6 live image**. The v1.7 menu is for a whole-SSD installation and offers a power-off option before any writes.

**[v1.7 full Xfce installer candidate](docs/FULL-XFCE.md)** targets one unencrypted SGL system on the entire SSD. Installing it erases Windows, WSL, recovery and the 128 GiB reservation. Verify the live radio and the read-only installer menu separately before an erase decision.

**[v1.6 Wi-Fi live trial](docs/WIFI-LIVE.md)** isolates the WCN7850 on PCIe4 in a disposable Xfce desktop. NVMe is disabled. This experiment has no installer and leaves the v1.5 installation path unchanged.

**[v1.5 dual boot with Windows](docs/DUAL-BOOT.md)** targets a dedicated 128 GiB SGL partition in the existing gap. The internal firmware boot entry is a separate step. The [ARM64 installation rehearsal](docs/results/v15-vm.json) reached graphical login with every byte outside the test partition preserved. [Image archive](https://github.com/Its-Mr-Y/sgl-yoga-83qr/tree/images/sgl-83qr-v1.5-xfce-dual) and [build report](docs/results/v15-build.json). The earlier v1.3 installers erase the entire SSD. Do not use them for dual boot.

**[v1.4 live Xfce](docs/LIVE-XFCE.md)** reached a working Space Grade Linux desktop on the physical 12-core Yoga. The [RAM-only archive](https://github.com/Its-Mr-Y/sgl-yoga-83qr/tree/images/sgl-83qr-v1.4-xfce-live) remains available.

**[First interactive bare-metal boot confirmed](docs/HARDWARE-TRIAL.md).** The [v1.2 Mahua](docs/V1.2.md) combined preview reached SGL rescue userspace on the 12-core X2E-80-100. The owner demonstrated keyboard input, diagnostics, payload verification and a manual shutdown. The Lenovo 83QR model covers several chips. The earlier 18-core device tree does not match this configuration.

This port targets a native UEFI Space Grade Linux workstation. The v1.8 target is a whole-SSD installation. The v1.5 dual-boot instructions apply only to the earlier layout. The v1 through v1.2 diagnostic images only run in RAM. Their kernels exclude PCI and NVMe.

## v1.3.1 reached the installer and detected the onboard SSD

The [v1.3 hardware trial](docs/HARDWARE-TRIAL.md) lost video during kernel startup. An installer menu was never observed. The [v1.3.1 test image](docs/INSTALLER.md) isolates the PCIe controller for the NVMe SSD by leaving the Wi-Fi and cellular controllers and their PHYs disabled. Only the board description and associated checksums change in the payload. [Image and payload checks](docs/results/v131-build.json) passed. The [physical trial](docs/HARDWARE-TRIAL.md) reached the installer menu, verified all five payload files and showed one 953 GiB NVMe SSD with four partitions, all read-only. **Preserve Windows while checking the live desktop and recovery path.**

## v1.3 Xfce installer built on 2026-12-21

The [v1.3 results and checksums](docs/results/v13-build.json) record an installation on a disposable ARM64 virtual disk, an installed system boot to the LXDM greeter, and separate optical and USB firmware checks. See the [installer guide](docs/INSTALLER.md) for the scope of each test and recovery requirements. The tested ISO is 238 MiB.

**[v1.3 Xfce installer](docs/INSTALLER.md) is experimental.** This is a separate build with PCIe and NVMe. Its text menu offers a whole-drive installation of a graphical SGL system. Confirmation erases Windows, the WSL build environment, data and recovery partitions. The v1.3.1 trial covers read-only storage discovery. Internal boot, a persistent graphical session and recovery still need hardware validation.

## Prior v1.2 rescue preview

The [installer preview](docs/INSTALLER-PREVIEW.md) built a rescue environment and an SGL ext4 base. On December 21, 2026, ARM64 virtual firmware found the bootloader on a simulated GPT disk and Linux reached systemd's multi-user target with the root partition mounted read-only. A separate diskless VM reached the same target using the ext4 bytes extracted from the combined ISO. The v1.2 hardware menu can verify the payload but cannot start that VM-only path or install the system. The [original run](docs/results/installer-preview.json) recorded a mismatch with a local v1.2 rebuild. The [follow-up](docs/results/installer-review.json) verified both published originals and passed all four checks. Keep virtual disks and VM kernels off the Yoga.

## First v1 build completed on 2026-12-21

[Build record and checksums](docs/results/v1-build.json) for source commit `fff77ee577c5`. The 67,215,360-byte `SGL-83QR-v1.iso` is a RAM-only diagnostic. See the [v1 hardware observation](docs/V1.1.md) and [v1.1 follow-up](docs/V1.2.md).

- BitBake reported all 2,067 tasks successful, including 399 reused tasks. The host was Ubuntu 26.04 on AArch64 WSL 2, outside the release's validated host list.
- The SGL initramfs booted on QEMU virt using the virtual test kernel. This test did not exercise the Yoga kernel, physical UEFI or laptop peripherals.
- The Linux 7.4 Yoga EFI kernel and matching device tree built successfully. Both Linux and Windows verified the hybrid ISO, including its GPT, El Torito entry, FAT32 boot files and checksums.
- The xorriso warning concerns file extraction. The ARM64 loader is in the embedded EFI system partition. Copying only the files shown when mounting the ISO omits that partition. Preserve the complete image.

## If starting with an empty SSD

An empty laptop cannot clone a repository on its own. Use another computer to prepare an external ARM64 Linux system **known to boot this board**, or use a separate Linux build host. Keep the internal SSD untouched until an SGL USB image has been built and tested. Have a separate bootable recovery USB and power supply.

A spare drive with a Linux filesystem is recommended for the Yocto build tree. Budget several hundred GB of free space for the extended stack. The target has 32 GB RAM. The rescue and system builds succeeded in an ARM64 WSL 2 ext4 environment on the X2 laptop. Keep the build tree off FAT/exFAT and out of RAM-only live sessions. If Windows is already gone, don't reinstall it for this project. Keep private board firmware outside Git. See [the hardware notes](docs/PORT.md).

Clone the private repo with GitHub CLI after signing in, or copy the offline Git bundle on a USB drive:

```sh
git clone /path/to/sgl-yoga-83qr.bundle sgl-yoga-83qr
cd sgl-yoga-83qr
```

## Separate upstream QEMU baseline

On a Linux host with [Yocto Scarthgap host requirements](https://docs.yoctoproject.org/5.0/ref-manual/system-requirements.html) satisfied, use an unprivileged, non-root account. The configuration check also works on macOS. A network connection is required for fetch and compilation.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install kas PyYAML
# Optional: export SGL_WORK_DIR=/absolute/path/on/a/large/linux/volume
scripts/sgl fetch
scripts/sgl check
# Linux only: choose ONE for the first build, beginning with base
scripts/sgl build base
# After verifying the base in an isolated QEMU environment:
# scripts/sgl build core     # Space ROS Jazzy core
# scripts/sgl build world    # larger Space ROS Jazzy package group
```

These use the [official meta-sgl build flow](https://github.com/Space-Grade-Linux/meta-sgl/blob/f5a226c6e6ce0bd323ac857c69ab7f0939a623a4/docs/building.md), Scarthgap and Space ROS 2026.04. `scripts/sgl` pins the SGL checkout and uses its local-checkout override. Other layer branches can still move; capture a full dependency lock before releasing. Select a different empty work directory rather than replacing an existing checkout. `work/build/tmp*/deploy/images/qemuarm64/` is for **QEMU only**. Upstream `kas/common.yml` permits empty root passwords for development: isolate these images and replace that policy before hardware deployment.

## Native hardware and the mission workstation

See [PORT.md](docs/PORT.md) for board evidence, remaining work, acceptance criteria and what to preserve. **Never flash the QEMU output to the Lenovo.** Complete hardware testing and flight qualification remain outstanding.

`reference/ubuntu-probe/` contains earlier Mac-based diagnostic work, isolated from SGL. Its stock Ubuntu filesystem, installer components and mainline test kernel are **not SGL**. It only reached GNOME in a generic ARM64 VM. Its NVMe blacklist intentionally prevents using it to install on the SSD. The source and checksum are included; not the 4.64 GB ISO, proprietary firmware, user data or build caches. Notes there about Windows are historical, not prerequisites.

## Original upstream profile checks

Fetched the pinned public SGL revision, verified the reference board DTS against Linux v7.4 and traversed the YAML includes for all three profiles. These are static checks, not `kas build`, BitBake, ROS or hardware tests. No disk was installed or modified on the target. Upstream files retain their own licenses.
