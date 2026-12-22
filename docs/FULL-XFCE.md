# v1.7 full SGL installation candidate for Yoga 83QR

**Installing this version destroys every partition on the internal SSD.** This includes Windows, WSL, the build cache, recovery and the 128 GiB reservation. The installed system is unencrypted. This is experimental software. A successful VM test does not establish that the Yoga firmware will boot the internal EFI partition.

The goal is one native Space Grade Linux system with Xfce, NetworkManager and WCN7850 support. The [v1.6 RAM trial](WIFI-LIVE.md) isolates the radio. The v1.7 candidate adds PCIe5 and NVMe while leaving cellular disabled. It uses a 1 GiB FAT32 EFI system partition and expands the ext4 root to the rest of the SSD. It never shrinks C: or uses the dual-boot reservation.

## Build and checks

Use the original regular ARM64 WSL user with the v1.3 build cache. Complete the Wi-Fi components first. From this checkout run `bash scripts/full-wsl`. The build waits for queued live packaging, validates the tarball against its matching Yocto ext4 deployment, modifies a private regular-file copy and checks the early and installed firmware. It keeps the Linux firmware, its notice and license in the local image. Keep firmware, passwords and personal logs out of the repository.

The rehearsal uses a private 16 GiB file, a distinct guest kernel and a VM-only archive. The tests require the installer to complete, the ESP contents to match, the disk root to boot and NetworkManager and the graphical greeter to run. The production image requires the physical profile and manual confirmation. It embeds the same kernel and board inside the payload and on the USB. The build checks FAT, ISO9660, the payload manifest and the EFI stub handoff before exporting the ISO, SHA-256 and test report. Guest tests cannot verify actual Wi-Fi, internal firmware boot or the Yoga's password prompts.

## Physical verification is separate from installation

Keep a verified off-device copy of the build and working recovery media before any erase decision. Confirm Wi-Fi in the RAM trial first. The **v1.7 FULL SSD** menu displays the adapter status, model, disk path, size and partitions while the target is read-only. Enter refreshes the menu and P then Enter powers down. Stop at this menu for the first hardware check. Confirm that the controller, bound driver and wireless PHY all appear alongside the expected 953 GiB internal NVMe.

The hardware installer checks DMI, board, PCIe routing, exactly one idle internal NVMe with 2,000,409,264 sectors of 512 bytes, the disk identity and the read-only state. Continuing requires a deliberate selection, a backup acknowledgement and a fresh erase phrase identifying that disk. There is no automatic physical install. A cancellation before the final confirmation leaves the partitions in place. Once writing starts an interruption can leave the machine unbootable.

The installed ESP uses the ARM64 fallback loader. The installer does not create a firmware boot entry. The laptop's ability to find and start that loader from internal storage needs hardware verification. The project retains the earlier [dual-boot notes](DUAL-BOOT.md) for history only.
