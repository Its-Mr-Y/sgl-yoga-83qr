# Space Grade Linux 0.1 with Xfce alongside Windows

The v1.5 dual-boot candidate targets the owner's **12-core 83QR and its current partition layout only**. It is experimental and unencrypted. The [archived image](https://github.com/Its-Mr-Y/sgl-yoga-83qr/tree/images/sgl-83qr-v1.5-xfce-dual) contains the installer and a separate boot-only payload. [Build measurements](results/v15-build.json) identify the files. Source revision `6ef02f0d75a1875b67bd38cf0bfca6b7e8a7ac2f` produced the image.

**Do not use v1.3 or v1.3.1 for dual boot.** Those installers replace the whole drive. v1.4 runs in RAM.

## Validation so far

The builder verified 4,920 Xfce filesystem entries, both compressed archives, the matching PCIe5-only DTB, kernel, EFI loader, FAT32 contents, GPT and El Torito boot entry. The Windows test run passed 103 tests and skipped 27. Reconstructing the 238 MiB ISO from the 16 raw parts yielded SHA-256 `d16ecca8a556b3e4aa1ed116ffaae887b1878cd83f0d28415fc09d6c13969e49`. The earlier hardware trials cover RAM Xfce and SSD detection separately. Physical dual boot, EFI registration and persistent login are untested. On December 21, 2026 the ARM64 VM rehearsal passed the six guard tests, the install and a second boot to the graphical login screen. The test used a separate virtual kernel and a private disk file. The eight GiB outside the VM's fifth partition had the same SHA-256 before installation, after installation and after boot. No real Windows partition or firmware was involved. The VM uses an 8 GiB p5 after its mock recovery partition. The Yoga has a 128 GiB p5 physically before Recovery. Recheck all actual GPT entries and geometry before using the installer. See the [VM results](results/v15-vm.json).

## Physical storage plan

The observed Windows layout includes a 146.484375 GiB unallocated interval between Windows and Recovery. Reserve 128 GiB at the beginning of that space and leave 18.484375 GiB free. There is no need to shrink Windows. The physical order differs from the partition numbering.

| GPT entry | Purpose | Start in bytes | Size in bytes |
| --- | --- | ---: | ---: |
| 1 | Existing EFI system | 1048576 | 471859200 |
| 2 | Microsoft reserved | 472907776 | 16777216 |
| 3 | Windows | 489684992 | 864335953920 |
| 5 | Proposed SGL root | 864825638912 | 137438953472 |
| 4 | Existing recovery | 1022112038912 | 2097152000 |

The reservation must be a new, unformatted GPT entry of project-specific type `b5228af3-2ce4-48f6-9bf0-ed53d14883c1` with 512-byte logical sectors. No drive letter, NTFS formatting, EFI formatting or re-use of an existing partition. A Windows basic-data volume is rejected. If Windows assigns different numbers, stop and reconcile the actual layout. Never renumber or delete Windows partitions to satisfy these checks. Windows inspection reported a fully decrypted C drive with protection off at the time of planning. Verify again before making a separate change.

The inspection script `scripts/inspect-dual.ps1` is read-only. Neither the builder nor the ISO creates the partition. Have a readable independent backup of anything needed, verified recovery media and AC power. Obtain separate approval before creating the reservation and again before changing the EFI system partition or firmware settings.

## Physical reservation confirmed

On December 21, 2026 the owner ran the reservation helper in Windows PowerShell 5.1. DiskPart reported success and the helper verified the original four GPT entries and the new 128 GiB partition at the expected offset and type. The reservation step requested no format or boot changes. This confirms the Windows-side partition layout only. The installer has not been run against the physical SSD, and native dual boot is still untested. Leave p5 unformatted for the installer.

## Windows reservation helper

The script `scripts/reserve-dual.ps1` defaults to a read-only preview. Only the explicit `-Reserve` switch from an administrator PowerShell session requests a change. Obtain approval for the partition-table update first. The helper verifies this Yoga, the Windows system disk, its identity, the four original partition types, their offsets and their sizes. It repeats the checks before handing a fixed plan to DiskPart. The only creation request uses the [documented GPT type and offset arguments](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/create-partition-primary) for one new partition without a drive letter or filesystem. It does not delete, convert, shrink, format, mount or change the boot configuration. It rejects a changed or ambiguous layout. A power failure or partitioning error can still make the computer unbootable.

The script compares the original entries again after creation. A verification failure can mean the reservation exists with unexpected numbering. Stop and inspect immediately. Do not retry a write or adjust Recovery to make a check pass. If Windows offers to format the new space, decline. The offline PowerShell fixtures exercise synthetic layouts and replace the creation routine with a counter. They cannot establish physical results.

## Install and boot boundaries

1. Validate in the disposable VM first. The Windows host runs the Linux checks in its existing WSL build environment using `bash scripts/test-dual`. This requires the pinned virtual kernel and QEMU, and checks the simulated first four partitions and the GPT before and after both guest runs.
2. Only after reserving and checking the exact new partition, use a spare USB written as the entire v1.5 hybrid image. The installer checks board, PCIe path, whole drive size, start and size of every partition and all five GPT types. A missing partition stops startup. It cannot create a partition, change the GPT or install any EFI files.
3. The menu holds the disk read-only. On a signature-free target it offers installation with a recovery acknowledgement and a fresh challenge naming p5. Signature probing cannot establish whether old raw data is valuable. The new allocation must be disposable. Other input cancels. Only p5 receives the filesystem. Existing partitions are marked read-only before the copy and checked again. The copy is read back, checked and expanded within p5. Local prompts set the yoga and administrator passwords. Keep credentials private.
4. On an existing SGL partition use **B** from the USB to check the persistent desktop. The boot path checks the filesystem, root marker, init and device identity before starting the system. Check login, create a small file under the home directory, restart, confirm the file survives, and verify Windows still starts separately. Allow time for file checks. Record the exact failure stage if any step stops.
5. For USB-free selection, the planned final step is a separate SGL firmware entry on the existing ESP. Leave Windows Boot Manager first. Verify ESP capacity, back up the ESP and record existing boot entries, then review the proposed SGL paths for collisions. Never replace the Windows bootloader or the fallback path. The setup is incomplete until both systems boot from the firmware menu with the USB removed.

## Internal boot files

The generated `internal-boot` folder is a staging tree only. Its loader belongs at `EFI/SGL83QR/BOOTAA64.EFI`. The unchanged tested loader and forced kernel command line expect `SGL.EFI`, `YOGA.DTB` and `INITRD.GZ` at the root of the same ESP. Refuse any existing path collision. The staged initramfs is the smaller installed-system version. Never copy the outer installer initramfs to the ESP. No EFI variable is written by Linux. The current kernel uses `efi=noruntime`. Firmware entry creation and discovery remain unverified on this machine.

## Limits and future expansion

The desktop uses software rendering. Wi-Fi and cellular PCIe controllers are disabled. Linux cannot mount ordinary USB storage with the current kernel. Keep Windows available for networking, the WSL build environment and recovery. Fn keys, power management, audio and Bluetooth require more work. The [trial notes](HARDWARE-TRIAL.md) distinguish what was observed.

The Windows partition is to the **left** of SGL. Removing it later does not extend ext4 automatically. Before changing the layout, prepare an updated boot initramfs that accepts the planned replacement layout. The current boot checks pin the original Windows geometry. Options include a separate Linux data volume or an offline, independently backed-up migration of the SGL root to the earlier free space, verified boot from that copy, and a subsequent expansion to the right. Preserve EFI bootability throughout.

## Reproduce the image

Run the following from the root of a fresh checkout of the [image archive branch](https://github.com/Its-Mr-Y/sgl-yoga-83qr/tree/images/sgl-83qr-v1.5-xfce-dual).

```sh
python3 scripts/restore-installer.py --candidate
python3 scripts/export-dual.py staged-boot
```

The archive contains 16 numbered raw image pieces. The restore command checks the raw image, manual installer profile, reconstructed hybrid ISO and published hashes. The export command only writes a new staging directory. To rebuild at the source revision instead, use the exact [v1.3.1 raw image](https://github.com/Its-Mr-Y/sgl-yoga-83qr/tree/images/sgl-83qr-v1.3.1-xfce) with `python3 scripts/build-dual.py SGL-83QR-v1.3.1-Xfce-installer.img work/candidate`. Compression may differ across zlib releases.
