# 83QR v1.3.1 Xfce installer archive

This experimental image tests the SSD controller with the Wi-Fi and WWAN PCIe paths disabled. [Source revision d4e84094133c](https://github.com/Its-Mr-Y/sgl-yoga-83qr/commit/d4e84094133c224371779eb0898a1b3e5b5b381e) and [validation results](installer-results.json). The device tree, desktop and image checks passed. Hardware and virtual boots of this revision remain untested.

**The first trial is for detection and cancellation only.** A confirmed installation deletes Windows, WSL, personal files and recovery partitions. Read the [installer guide](../docs/INSTALLER.md) and [earlier trial notes](../docs/HARDWARE-TRIAL.md).

Download this branch including all 16 numbered parts. Run **python3 scripts/restore-installer.py --ssd-only** from the repository root to restore the 238 MiB ISO and checksum. Add **--img** to restore the 125 MiB raw USB image instead. Both digests are checked before export. Individual pieces cannot be used as boot media.
