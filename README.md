# Recovery files for the installed Yoga (working kernel of December 22, 2026)

These booted the installed system from the internal SSD. **Booting them from USB has not been tested.**

1. On any computer, download this branch (Code, then Download ZIP).
2. Copy `EFI`, `SGL.EFI`, `INITRD.GZ` and `YOGA.DTB` to the top of a FAT32 USB stick. Do not format or erase the Yoga's SSD.
3. Boot the Yoga from the stick with the firmware boot menu. Unlock as usual: it should start your installed system.
4. Put the working files back, as root:

       mount /dev/nvme0n1p1 /mnt
       cp /mnt/PREV/SGL.EFI /mnt/SGL.EFI
       sync; umount /mnt

`INITRD.GZ` contains Wi-Fi and Bluetooth firmware from linux-firmware, with its licence notices. Keep this branch out of `main`.
