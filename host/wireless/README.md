# WCN7850 Wi-Fi 7 (`ath12k`) and Bluetooth (`hci_qca` / BlueZ) host setup

| File | Installed as |
| --- | --- |
| `sgl-wireless-diag` | `/usr/local/bin/sgl-wireless-diag` (755) |
| `sgl-bt-setup` | `/usr/local/bin/sgl-bt-setup` (755) |
| `90-sgl-wifi-ps.conf` | `/etc/NetworkManager/conf.d/90-sgl-wifi-ps.conf` (644) |

## Wi-Fi power-save vs low-latency profile

`90-sgl-wifi-ps.conf` sets NetworkManager's global `[connection] wifi.powersave = 2` (disabled) to avoid `ath12k` / PCIe4 MHI and L1SS wake jitter on the WCN7850. To prioritize battery life over latency, change the value to `3` (enabled) and reload NetworkManager:

```sh
systemctl reload NetworkManager
```

## Diagnostics (`sgl-wireless-diag`)

Run `sgl-wireless-diag` to inspect:

- Built-in kernel symbols (`CONFIG_ATH12K`, `CONFIG_MHI_BUS`, `CONFIG_QRTR_MHI`, `CONFIG_POWER_SEQUENCING_QCOM_WCN`, `CONFIG_BT_HCIUART_QCA`, `CONFIG_RFKILL`)
- `rfkill` soft/hard block state
- PCIe4 (`pcie@1bf0000`) WCN7850 (`17cb:1107`) driver binding (`ath12k_pci`), link speed/width, and PCIe ASPM/L1SS parameters
- Registered `ieee80211` PHY, interface `power_save` state, `iw reg get`, and NetworkManager state
- `uart14` (`serial@a98000`) DT `max-speed = 3200000`, serdev binding, `/sys/class/bluetooth/hci0`, and native BlueZ (`bluetoothd`, `bluetooth.service`, D-Bus policy, `/var/lib/bluetooth`)
- Presence of `/usr/lib/firmware/ath12k/WCN7850/hw2.0/*`, `/usr/lib/firmware/qca/*`, and `regulatory.db{,.p7s}`

Use `--check` for a non-zero exit code on missing critical components, and `--logs` to include recent filtered `dmesg` lines. By default, SSIDs, PSKs, connection names, and local device addresses are not printed.

## Bluetooth enablement & smoke test (`sgl-bt-setup`)

On the Yoga 83QR, `hci_qca` loads QCA firmware from `INITRD.GZ` during early boot and reloads from `/usr/lib/firmware/qca/` on the installed ext4 root after `switch_root`. Native BlueZ (`bluez5` / `bluetooth.service` on the system D-Bus) is required rather than the unprivileged Alpine `bwrap` sandbox (`host/desktop/sgl-alpine`), which cannot own `org.bluez` or manage `/var/lib/bluetooth`.

```sh
sgl-bt-setup status              # Inspect hci0, QCA rootfs firmware, and BlueZ service
sgl-bt-setup stage-qca <dir>     # Copy pinned QCA files into /usr/lib/firmware/qca (if missing)
sgl-bt-setup enable              # Unblock rfkill, start/enable bluetooth.service, power on hci0
sgl-bt-setup smoke               # Verify bluetooth.service + hci0 power + bounded 10s scan
sgl-bt-setup scan                # Run bounded scan and list discovered devices
sgl-bt-setup pair <MAC>          # Pair, trust, and connect a Bluetooth device
sgl-bt-setup reload-fw           # Verify rootfs QCA files and power-cycle hci0
```

## Removal

Delete `/usr/local/bin/sgl-wireless-diag`, `/usr/local/bin/sgl-bt-setup`, and `/etc/NetworkManager/conf.d/90-sgl-wifi-ps.conf`, then run `systemctl reload NetworkManager`.

## Verification status

- **Static checks (verified in repo):** Shell syntax (`sh -n` and `bash -n`) and Unix LF line endings verified on `sgl-wireless-diag` and `sgl-bt-setup`; repository invariants verified via `verify_branch.py`.
- **Physical Yoga 83QR hardware (unverified for these new files):** These scripts and `90-sgl-wifi-ps.conf` have not yet been executed on physical Yoga Slim 7x Gen 11 (83QR) hardware. Prior v1.8 physical results (Wi-Fi interface working; Bluetooth power-on pass with scan inconclusive due to missing native BlueZ) are documented in [HARDWARE-KERNEL.md](../../docs/HARDWARE-KERNEL.md).
