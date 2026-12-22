# Space Grade Linux v1.4 live desktop for Lenovo Yoga 83QR

This archive contains a temporary Xfce hardware trial for the 12-core X2E-80-100. The system runs in memory and the board description disables all PCIe hosts. No installation program is included. The [source revision](https://github.com/Its-Mr-Y/sgl-yoga-83qr/commit/d3c380647a53d5b8155cea29d8bba320c9ecae92) and [build record](live-results.json) describe this experimental image. Physical boot and login are untested.

Read the [trial guide](../docs/LIVE-XFCE.md) and the [earlier hardware observations](../docs/HARDWARE-TRIAL.md). Keep Windows and recovery intact.

Download the entire branch including all 16 numbered parts. Run **python3 scripts/restore-installer.py --live** at the repository root to reconstruct the 220 MiB ISO and checksum. Add **--img** for the 125 MiB raw image instead. Both digests are checked before export. Individual pieces cannot be used as boot media.
