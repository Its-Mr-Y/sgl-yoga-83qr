# v1.8 install failure: resize2fs orphan-file corruption

Symptom on the Yoga: `can't read superblock on /dev/mapper/sglroot` during installation.

The installer copies a small ext4 image, then grows it to fill the SSD with resize2fs 1.47.0. Growing far enough relocates blocks of the ext4 orphan file without updating their checksums. The kernel logs `ext4_init_orphan_info: orphan file block 10: bad checksum` and the mount fails. resize2fs itself exits 0. This is a [known upstream bug](https://lists.openwall.net/linux-ext4/2024/01/17/7).

Reproduced with the v1.3.1 desktop image on a sparse file of the Yoga's root size, without LUKS or NVMe, using both x86-64 and the installer's own ARM64 e2fsprogs. The same image mounts after growing to 14.98, 128, 500, 580 and 600 GiB. The VM rehearsal used a 16 GiB disk, so it could not catch this.

Fix: `e2fsck -fp` directly after `resize2fs` in `luks-installer` and `installer-init`. Exit 1 (errors corrected) is accepted. The v1.8 desktop image itself was not available for this test, and the fix is untested on the Yoga.

`scripts/build-v181.py` rebuilds the v1.8 ISO with only the installer program changed. Its input is the v1.8 ISO or a raw copy of the USB stick.
