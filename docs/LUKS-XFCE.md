# Experimental v1.8 encrypted SGL for the Yoga 83QR

The full installer replaces every partition on the internal SSD. That includes Windows, WSL, recovery and the earlier 128 GiB reservation. No dual boot or in-place conversion is offered. Keep separate installation and recovery media, a verified off-device backup, and access to another computer. This build has no confirmed encrypted boot on the Yoga.

## What is protected

The first 1 GiB partition is an unencrypted EFI system partition with the loader, kernel, device tree and early unlock environment. There is no disk key in that environment. The second partition holds LUKS2 with ext4 for SGL and home directories. The installer uses cryptsetup, dm-crypt, AES-XTS and Argon2id. It requires a disk passphrase at boot. The desktop account has its own password.

This protects new data at rest while the volume is locked. The unsigned boot chain does not protect against replacement of the boot files. The installation does not sanitize leftover data from the old Windows partitions. The ISO itself is a generic unencrypted installer.

Use a strong, unique passphrase you can enter with the early US keyboard layout. Keep an offline copy private. There is no built-in recovery password, automatic unlocking or TPM enrollment. If you lose the only passphrase, you can lose access permanently. After a successful installation, make a separate protected LUKS header backup with cryptsetup. A header backup cannot substitute for a passphrase or a data backup.

## Trial before installation

After image verification, **T** at the menu creates a 64 MiB file on tmpfs. Use a disposable test phrase. Enter it twice for creation and once for unlock. The installer checks the mapping, writes and reads a short test string, closes the mapping and checks that the SSD stays read-only. Look for `LUKS-TRIAL-PASS`. Enter powers off. **P** powers off from the menu. A failure or a blank screen is a reason to stop. Never send a passphrase or a key in a report.

The RAM trial cannot establish that the firmware will boot the internal drive, the installed system will unlock on this keyboard or that Wi-Fi will associate. Check connectivity independently with the live image.

**I** opens the destructive installation dialogue. Only use this after a separate decision to lose the entire disk. The installer requires two confirmations and rechecks the target. Partition changes begin **before** the real passphrase prompt. Cancelling or failing after that point cannot restore the previous layout. The installer copies and verifies the filesystem through the unlocked mapping, then closes it and writes the EFI files. It has no plaintext root fallback.

## Build and checks

From the original ARM64 WSL account with the pinned v1.7 build cache, use `bash scripts/luks-wsl all`. The optional `components` stage builds the early tools and hardware and VM kernels. The `package` stage verifies those cached components before rebuilding the desktop with cryptsetup. No physical device is passed to QEMU.

The virtual test uses a fresh temporary phrase, no saved serial transcript and a disposable 16 GiB disk. It checks the RAM trial leaves the disk blank, rehearses installation, checks the LUKS2 header and reads back the EFI files. It boots the virtual kernel and installed initramfs directly to check unlock and graphical login. Separate firmware tests check the removable image. Results go under `work/encrypted-*/` with the ISO and SHA-256 sidecar after successful checks. Hardware verification is separate.

See [cryptsetup luksFormat](https://man7.org/linux/man-pages/man8/cryptsetup-luksFormat.8.html), [cryptsetup open](https://man7.org/linux/man-pages/man8/cryptsetup-open.8.html) and the [kernel dm-crypt documentation](https://docs.kernel.org/admin-guide/device-mapper/dm-crypt.html).
