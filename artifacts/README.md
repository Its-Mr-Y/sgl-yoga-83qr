# 83QR v1.3 Xfce installer archive

Built from [source 4cf273416389](https://github.com/Its-Mr-Y/sgl-yoga-83qr/commit/4cf27341638990ddcea238410e3c6d818ee6e196). The [report](installer-results.json) records a successful install and graphical login check on a virtual disk and three firmware probes. Internal NVMe, graphical login and internal UEFI boot are untested on the physical Yoga.

**This experimental installer can erase the entire internal SSD.** Read the [installer and recovery guide](../docs/INSTALLER.md). A first hardware inspection should end with poweroff at the menu. Keep backups and independent recovery media.

The 16 numbered parts hold one complete 125 MiB raw image. The 238 MiB hybrid ISO is reproducible byte-for-byte from this image without recompiling or fetching any packages. Download this branch including all parts, then run **python3 scripts/restore-installer.py** at the repository root to recover the ISO and its checksum, or add **--img** for the raw image. The restoration command writes regular files only and verifies both digests. Individual pieces are unusable on their own.
