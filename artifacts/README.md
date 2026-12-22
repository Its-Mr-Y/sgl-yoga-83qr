# SGL v1.5 dual boot archive for the 12-core Yoga 83QR

See [the dual boot guide](../docs/DUAL-BOOT.md) before using these files. Use the full checkout with all 16 parts. From the root, run `python3 scripts/restore-installer.py --candidate` to reconstruct the ISO. An independent `python3 scripts/export-dual.py staged-boot` extracts boot-only files for review. Neither command prepares a partition, edits firmware or installs an OS. Never use the v1.3 whole-drive images to dual boot.
