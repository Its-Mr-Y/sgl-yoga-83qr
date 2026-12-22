# First interactive SGL boot on the 12-core Yoga 83QR

On December 21, 2026 the owner recorded the [v1.2 combined preview](results/installer-preview.json) running directly on the Snapdragon X2 Elite X2E-80-100. The owner reported responses to all six menu actions through poweroff. The observations below use elapsed video time, independent of Linux uptime. No video, personal identifiers or raw logs are included in this repository.

| Time | Evidence |
| --- | --- |
| 0:00–0:12 | The USB loader progressed from amber to green and the EFI stub started. |
| 0:23–0:30 | Kernel output continued beyond the point where the earlier trial lost video. The `RESCUE-PID1` marker is visible at 0:29.6. The rescue menu and thermal readings follow. |
| 0:30–1:41 | Kernel output scrolled the menu away, including repeated SCMI channel setup failures for protocol 0x10 and pending clock, interconnect and power dependencies. The console still accepted input. |
| 1:44–1:52 | Enter brought the menu back. Keyboard input produced `KEYBOARD-PASS`. |
| 1:56–2:00 | Hardware output included thermal zone readings. Block inventory returned an empty list as expected for the storage-disabled profile. |
| 2:03–2:06 | Mounts showed rootfs, devtmpfs, proc and sysfs. The manual verification printed `PAYLOAD-PASS` at about 102 seconds of kernel uptime. |
| 2:07 | After the poweroff command, the console showed the shutdown request and USB controller teardown. The display went dark. The owner reported poweroff. |

This confirms interactive rescue userspace on physical hardware. The menu is reached only after the supplied board description and twelve CPU nodes pass preflight. It does not prove all twelve cores were online, that power management works reliably, or that the system can restart from internal storage. The empty inventory is intentional and provides no test of NVMe. The automatic shutdown timer did not expire during this manual test.

The ext4 payload passed its checksum check. Only the [virtual rehearsal](results/installer-review.json) has started that filesystem with systemd so far. Development has moved to the [Xfce installer](INSTALLER.md). Keep the original preview as a fallback and preserve the Windows recovery path.

## v1.3 Xfce installer trial on December 21, 2026

The ARM64 loader reached green and the EFI stub started Linux. The recording shows kernel console output, including the EFI DRM framebuffer, followed by Qualcomm PCIe messages at about 21.5 seconds in the clip (5.84 seconds of kernel uptime). The last readable lines mention a missing controller `vdda` supply and a dummy regulator. The screen was dark by 21.54 seconds and remained dark through the end of the 60.54-second recording. The owner reported needing to hold the power button. No kernel panic, installer marker, drive selection, installation or automatic reboot was visible. This does not establish whether the system stalled or continued without a working display.

The [Qualcomm driver](https://github.com/torvalds/linux/blob/v7.4/drivers/pci/controller/dwc/pcie-qcom.c) can probe asynchronously. The last printed line alone cannot identify the failure. The controller's `vdda` warning does not establish loss of SSD power. The [board source](../hardware/glymur-lenovo-yoga-slim7x.dts) assigns a separate 3.3 V supply to PCIe5 and separate supplies to its PHY.

The v1.2 and v1.3 media shipped identical board descriptions. Only v1.3 started these PCIe host drivers. In the compiled tree the internal display PHY at `faac00` and the Wi-Fi and WWAN PHYs reference the same PLL supply, `vreg_l4f_e1`. The SSD PHY uses `vreg_l4h_e0`. This suggests a focused experiment. [v1.3.1](INSTALLER.md) removes both unused radio paths from probing while leaving the SSD controller active. No regulator settings are changed. Success requires a visible, responsive menu with the correct SSD and a clean cancellation. If video is lost again, record the last visible messages before making another change. Do not enter commands blindly.

## v1.3.1 physical storage discovery on December 21, 2026

In the next trial, the Yoga displayed the Space Grade Linux Xfce installer with `INSTALLER-PID1` and `INSTALLER-READY`. All five files passed the in-memory integrity check. The [installer](../scripts/installer-init) requires the expected board identifiers, 12 CPU nodes and one eligible NVMe device on PCIe5 to display this menu. It sets the disk read-only before offering a choice.

The screen showed a 953 GiB SanDisk NVMe device at `/dev/nvme0n1` and four partitions. All five rows showed `RO 1`. No installation or disk write was observed. Additional SCMI protocol 0x10 and deferred device messages scrolled past the menu. The display was still readable at about 37 seconds of kernel uptime. These messages did not prevent storage discovery. The single successful trial does not establish the root cause of the earlier loss of video.

The photo confirms the menu and read-only state. It cannot demonstrate keyboard response, clean shutdown, a desktop session, physical writes or a subsequent boot from the internal drive. The next useful test is an isolated graphical session in RAM that leaves the Windows and recovery partitions inaccessible. Keep the original installer and recovery paths available.

## v1.4 Xfce ran on the physical Yoga

On December 21 the owner reached Xfce and used the terminal on the internal display. The screen showed Space Grade Linux 0.1 (wone), CPUs 0 through 11 online, approximately 31 GiB of visible memory, no swap and an empty block list. The temperature readings were a snapshot, not a sustained thermal test. The owner confirmed Fn+Space controlled keyboard backlighting and reported that other Fn combinations did not always perform their expected actions.

The live root was in RAM. This test did not exercise persistent login, SSD writes, internal firmware startup or Wi-Fi. The Windows network driver identifies a Qualcomm FastConnect 7800, PCI 17cb:1107. The board describes a WCN7850 on PCIe4. The shipping kernel configuration has CFG80211, MHI_BUS and loadable modules disabled. No ath12k driver, radio firmware or Wi-Fi connection manager was included. The earlier failure with both PCIe4 and PCIe6 enabled does not isolate a cause.

A future wireless test should change one controller at a time on separate live media. Keep the cellular host off, initially leave NVMe off, validate the PCIe4 link and driver prerequisites, and verify the correct firmware and board data before trying association. Keep the offline installer and Windows bootable during that work.

## v1.8 on the physical Yoga

The owner reported that the **T** trial passed on the 83QR using the [v1.8 encrypted installer](LUKS-XFCE.md). The trial accepts a disposable passphrase, creates and opens a LUKS2 volume in RAM, checks a short write and readback through the mapping, closes it and checks the SSD read-only flag again. The owner also confirmed Wi-Fi internet access in SGL. The exact live image used for that connection was not recorded.

The [build report](results/v18-build.json) records the earlier automated VM tests and the hardware status at build time. The RAM trial does not exercise SSD installation, firmware boot from the internal EFI partition, unlock of the installed root or persistent Xfce login. Check connectivity again after installation.
