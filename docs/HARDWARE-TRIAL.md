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

The ext4 payload passed its checksum check. Only the [virtual rehearsal](results/installer-review.json) has started that filesystem with systemd so far. The next experiment is a supervised RAM-only boot of the same filesystem on the Yoga, retaining the rescue path and the storage exclusions. Keep the original preview as a fallback and preserve the Windows recovery path.
