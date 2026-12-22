# v1.9 read-only SSD diagnostic

## Why this exists

The v1.8 encrypted install on the Yoga stopped with `can't read superblock on /dev/mapper/sglroot`. util-linux mount prints that message for **EIO**: the volume unlocked, but reading it back failed. It failed at `mount -t ext4 ... /target` in `scripts/luks-installer`, the first point where the installer actually read the SSD. Every earlier "verification" (the sha256 readback, `e2fsck`, `resize2fs`, and the 13-byte RAM-trial readback) re-read data the same block device had just written, so those reads came from the page cache. Before December 22 the Yoga's NVMe had only been enumerated read-only. No hardware test had read data back from it.

The installer also set `kernel.printk` to 1, so the kernel's `nvme`/I/O error lines never appeared on screen.

This image answers one question without the lost WSL build cache: **do raw reads from the internal SSD fail, or only reads through dm-crypt?**

## What it is

The archived, hash-pinned v1.3.1 image with:

- the same EFI loader, kernel (NVMe built in, no dm-crypt) and PCIe5-only device tree that enumerated the SSD on this Yoga, unchanged;
- the installer payload removed, along with every disk-writing or repair tool (`sfdisk`, `fdisk`, `mkfs.*`, `e2fsck`, `resize2fs`, `shred`, `fstrim`, `losetup`, ...);
- `scripts/diag-init` as PID 1.

The diagnostic checks the board and finds `nvme0n1` on PCIe5. It sets the disk and every partition read-only before the first read, and checks the lock again at the end. Then it runs direct (`O_DIRECT`, uncached) reads:

| Test | Reads |
| --- | --- |
| T1 | First 1 MiB of the disk, checks the GPT header |
| T2 | LUKS2 header on p2, magic and data offset |
| T3 | 4 KiB (the size a mount reads first) and 4 MiB at the encrypted data start; reports whether the content looks like ciphertext, zeros or old data |
| T4 | The first 1 GiB of the region the installer copied the desktop into, in 16 MiB reads |
| T5 | Only if T4 failed: the same scan after lowering `max_sectors_kb` to 128 (request size only, nothing on the disk changes) |
| T6 | 4 MiB samples at 1, 64, 256, 512 and 900 GiB |

After each test it shows the new kernel lines that mention NVMe, PCIe, block I/O, the SMMU, timeouts or resets. It finishes with one verdict:

- **A**: raw reads work and the data area holds ciphertext. The NVMe path is fine; look at dm-crypt and the v1.8 kernel/device tree.
- **B**: raw reads work, but the data area doesn't look encrypted. The writes didn't land.
- **C**: large reads fail and small ones work; smaller transfers fix it. DMA/transfer-size problem (NVMe, PCIe or IOMMU).
- **D**: raw reads fail on the NVMe itself, before encryption is involved.
- **E**: there's no partition 2 to test.

Menu: **L** pages the full kernel log, **S** opens a shell (the disk stays read-only; the shell warns if that changes), **P** powers off.

## Using it

1. On another computer, write `SGL-83QR-v1.9-SSD-read-diagnostic.img` to a spare USB drive as a whole-disk image. You can use balenaEtcher, or on Linux, after checking the device with `lsblk`: `sudo dd if=SGL-83QR-v1.9-SSD-read-diagnostic.img of=/dev/sdX bs=4M conv=fsync status=progress`. This erases that USB drive only. Check the SHA-256 against the `.sha256` file first.
2. AC power. Secure Boot off, as for the earlier trials. Use the one-time boot menu (F12 / Fn+F12) and pick the USB.
3. Expect the loader's BLUE/AMBER/GREEN lines, kernel output, then `SGL-83QR: DIAG-PID1`, `DIAG-READONLY`, the tests and `DIAG-DONE`. The scan prints dots. A hung read is stopped after 2 minutes and reported as `hang`.
4. Photograph the screen from `DIAG-READONLY` to the verdict. If there are kernel error lines, press **L** and photograph the region around them as well. Then **P**.

## What has been tested

- `sh -n` and shellcheck.
- `tests/diag-harness.sh` against a loop-backed fake SSD with a real GPT and LUKS2 header and a random data area. This was run twice: with the host's tools, and inside the extracted image initramfs using its own ARM64 BusyBox, coreutils `dd` and util-linux `blockdev` under qemu-user. It covered the normal path (verdict A) and no partition 2 (E), plus injected EIO for large reads that recover at a smaller request size (C) and for all reads (D). In every run the read-only lock held and the LUKS header was unchanged.
- `build-diag.py` checks the base image hash, the unchanged PCIe5 device tree, kernel and loader, that no disk writer remains, archive readback and the FAT/GPT media audit.

Not tested: booting in QEMU (the kernel and device tree are Yoga-only) or on the Yoga. This image uses the v1.3.1 kernel and device tree. v1.8 used a later kernel with dm-crypt, and a device tree with the PCIe4 Wi-Fi host enabled. So verdict A or B means the next diagnostic should use the v1.8 `SGL.EFI` and `YOGA.DTB` from the v1.8 USB stick.
