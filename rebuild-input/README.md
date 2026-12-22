# Rebuild the 128 GiB dual-boot candidate

These 16 inputs are the untouched v1.3.1 base, **not boot media**. Never write or concatenate them to a device. The private recovery checkout includes every source and input needed for the v1.5 transformation. All file operations use regular files in the checkout. No physical disk, partition or EFI interface is involved.

Use a clean checkout with Git line-ending conversion off. Use Python 3.11 or newer with zlib 1.3.2 to match the original builder. From the root run `python3 -B scripts/recover-dual.py`. The helper verifies the source and input hashes, builds in a temporary directory, and publishes into `work/candidate` only after both output image hashes and the internal boot file hashes match the original build. A different compression implementation may stop with a reproducibility error.

Expected SHA-256 of `SGL-83QR-v1.5-Xfce-dual.iso` is `d16ecca8a556b3e4aa1ed116ffaae887b1878cd83f0d28415fc09d6c13969e49`. The original image passed a separate 16-piece restoration on Windows. This convenience script has not been executed on a second host. See [the dual-boot guide](../docs/DUAL-BOOT.md) for outstanding tests and installation limits.
