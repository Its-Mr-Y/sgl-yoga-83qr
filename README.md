# Boot files running on the Yoga (kernel of December 22, 2026, with display driver)

Copied from the boot partition of the installed laptop. It includes the built-in display,
backlight, dock Ethernet, USB audio and internal audio drivers, with the patches in
`kernel/patches` on `main`. The display works with it. Dock Ethernet and audio are untested.

This kernel booted from a USB stick and from the internal SSD. To use it, copy `EFI`,
`SGL.EFI`, `INITRD.GZ` and `YOGA.DTB` to the top of a FAT32 USB stick and boot the stick.
Do not format or erase the Yoga's SSD. `images/sgl-83qr-recovery` holds the older kernel
without the display driver.

`INITRD.GZ` contains Wi-Fi and Bluetooth firmware from linux-firmware, with its licence
notices. Keep this branch out of `main`.
