# WCN7850 Wi-Fi 7 (`ath12k`) and Bluetooth (`hci_qca` / BlueZ) on Yoga 83QR

This document records the wireless device-tree validation, kernel symbol requirements, Wi-Fi 7 power-management profile, Bluetooth enablement helpers, and current BlueZ rootfs status on branch `feat/compat-wifi7-bt-wcn7850` for the Lenovo Yoga Slim 7x Gen 11 (`83QR`, 12-core X2E-80-100 Mahua).

## 1. Hardware & Device-Tree Wiring

The pinned upstream board source [hardware/glymur-lenovo-yoga-slim7x.dts](../hardware/glymur-lenovo-yoga-slim7x.dts) remains unmodified (`SHA-256: daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c`). At build time, [scripts/mahua.py](../scripts/mahua.py) adapts it to the 12-core Mahua topology (`2 x 6` clusters, cluster-2 PMIC/thermal omissions).

- **WCN7850 PMU (`wcn7850-pmu`)**: powered by `VREG_WCN_0P95` (950 mV, fed by `VREG_WCN_3P3` at 3.3 V on TLMM GPIO 94) and `vreg_l15b_e0` (1.8 V), with `wlan-enable-gpios` (TLMM GPIO 117) and `bt-enable-gpios` (TLMM GPIO 116), supplying 10 internal PMU LDOs (`ldo0`–`ldo9`).
- **Wi-Fi 7 (`ath12k_pci` on PCIe4)**: `pcie@1bf0000` (`linux,pci-domain = 4`), `phy@1bf6000` (`vreg_l1c_e1` 912 mV, `vreg_l4f_e1` 1.2 V), `pcie@0` (`reset-gpios` TLMM GPIO 146 active-low, `wake-gpios` TLMM GPIO 148 active-low, `pcie4_default` pins 146/147/148), and `wifi@0` (`compatible = "pci17cb,1107"`).
- **Bluetooth (`hci_qca` on UART14)**: `serial@a98000` (`/aliases/serial1`, `qup-uart14-default-state` pins 56–59) with child `bluetooth` (`compatible = "qcom,wcn7850-bt"`, `max-speed = <3200000>`).
- **Safety invariants**:
  - TLMM `gpio-reserved-ranges = <4 4>, <10 2>, <44 4>, <65 1>` is preserved (`<65 1>` protects EC reset, which requires battery disconnection if asserted).
  - All critical thermal trip points remain `<= 115000` mC (115 °C).
  - `pcie6` (`pcie@1c00000`, `linux,pci-domain = 6`, WWAN) uses non-overlapping `iommu-map`, `msi-map`, MMIO `reg`, `ranges`, and GPIOs (`149`, `150`, `151`, `246`), shares no WCN7850 PMU rails, and remains `disabled` in trial/installed builds.

### Tuning Overlay & Validator

- [hardware/overlays/yoga-83qr-wcn7850-tune.dtso](../hardware/overlays/yoga-83qr-wcn7850-tune.dtso):
  - Explicitly binds `pinctrl-0 = <&qup_uart14_default>` and `wakeup-source` on `&uart14`, and asserts `compatible = "qcom,wcn7850-bt"` and `max-speed = <3200000>` on `bluetooth`.
  - Sets `status = "okay"` on `&pcie4` and `&pcie4_phy`, adds `wakeup-source` on `&pcie4` and `&pcie4_port0`, and sets `t-power-on-us = <100>` alongside `reset-gpios` (GPIO 146) and `wake-gpios` (GPIO 148) on `&pcie4_port0`.
- [scripts/check-wireless-dt.py](../scripts/check-wireless-dt.py): validates a compiled `.dtb`, raw disk `.img` (`YOGA.DTB`), or `.dts` (with optional `--overlay` `.dtso`/`.dtbo` and `--require-pcie6-disabled`) for all PMU regulators/LDOs, PCIe4 Wi-Fi 7 wiring, UART14 BT wiring, TLMM reservations, and PCIe6 WWAN isolation.

```sh
python3 scripts/check-wireless-dt.py --overlay hardware/overlays/yoga-83qr-wcn7850-tune.dtso
```

## 2. Kernel Built-in Symbols & Out-of-Tree Firmware

[kernel/wireless-wcn7850.txt](../kernel/wireless-wcn7850.txt) lists the required built-in symbols under SGL's monolithic kernel policy (`CONFIG_MODULES=n`, `CONFIG_EXTRA_FIRMWARE=""`):

- **Wi-Fi 7 (`ath12k`)**: `NET`, `NETDEVICES`, `PACKET`, `UNIX`, `INET`, `IPV6`, `WIRELESS`, `WLAN`, `RFKILL`, `CFG80211`, `CFG80211_REQUIRE_SIGNED_REGDB`, `CFG80211_USE_KERNEL_REGDB_KEYS`, `MAC80211`, `PCI`, `PCI_MSI`, `PCI_DOMAINS_GENERIC`, `PCI_HOST_COMMON`, `PCIE_DW_HOST`, `PCIE_QCOM`, `PCIE_QCOM_COMMON`, `PCI_PWRCTRL_GENERIC`, `PHY_QCOM_QMP_PCIE`, `ARM_GIC_V3_ITS`, `POWER_SEQUENCING`, `POWER_SEQUENCING_QCOM_WCN`, `QCOM_SCM`, `QCOM_QMI_HELPERS`, `QRTR`, `QRTR_MHI`, `MHI_BUS`, `WLAN_VENDOR_ATH`, `ATH12K`.
- **Bluetooth (`hci_qca` / BlueZ)**: `BT`, `BT_BREDR`, `BT_LE`, `BT_RFCOMM`, `BT_RFCOMM_TTY`, `BT_BNEP`, `BT_BNEP_MC_FILTER`, `BT_BNEP_PROTO_FILTER`, `BT_HIDP`, `BT_HCIUART`, `BT_HCIUART_SERDEV`, `BT_HCIUART_QCA`, `BT_QCA`, `SERIAL_DEV_BUS`, `SERIAL_DEV_CTRL_TTYPORT`, `SERIAL_QCOM_GENI`, `HID`, `UHID`.
- **Firmware loader**: `FW_LOADER`, `FW_LOADER_SYSFS`, `FW_LOADER_USER_HELPER`.
- **Excluded**: `ATH12K_AHB`, `MHI_BUS_EP`, `FW_LOADER_USER_HELPER_FALLBACK`, `PCI_PWRCTRL_TC9563`, and loadable modules.

Proprietary firmware stays out of Git, pinned to `linux-firmware` `e08b01ffbcfea57ec1ce97ed20f11520cc09a906`:

- **Wi-Fi 7** ([scripts/wifi-firmware.py](../scripts/wifi-firmware.py)): `/usr/lib/firmware/ath12k/WCN7850/hw2.0/{amss.bin,m3.bin,board-2.bin,Notice.txt,LICENSE.QualcommAtheros_ath10k}` (`board-2.bin` matched to `17cb:1107`, subsystem `17aa:e0e9`, QMI `2/255`).
- **Bluetooth** ([scripts/hw-boot.py](../scripts/hw-boot.py)): `/usr/lib/firmware/qca/{hmtbtfw20.tlv,hmtnv20.bin,hmtnv20.b10f,hmtnv20.b112,hmtnv20.b201,hmtnv20.b202,LICENSE.qcom,NOTICE.qca}`. Because `hci_qca` is built in, it loads `qca/*` from `INITRD.GZ` during early boot and reloads from `/usr/lib/firmware/qca/` on the ext4 rootfs after `switch_root` on HCI reset or power cycling.

## 3. BlueZ Yocto Integration & Host Configuration

### Additive Yocto / `kas` BlueZ Integration

In [HARDWARE-KERNEL.md](HARDWARE-KERNEL.md#results-on-the-yoga), Bluetooth power-on passed while scan was recorded as inconclusive. Two root causes applied:

1. **Missing native BlueZ in the baseline SGL Wi-Fi rootfs**: [sgl-yoga-wifi.bb](../meta-sgl-lenovo-glymur/recipes-core/images/sgl-yoga-wifi.bb) and [kas/yoga-83qr-wifi.yml](../kas/yoga-83qr-wifi.yml) install `NetworkManager`, `wpa-supplicant`, `iw`, `util-linux-rfkill`, and `wireless-regdb-static`, but omit `bluez5` (`bluetoothd`, `bluetoothctl`, `bluetooth.service`, `/etc/dbus-1/system.d/bluetooth.conf`) and `DISTRO_FEATURES += "bluetooth"`. The `bluez` package in [host/desktop/alpine-packages.txt](../host/desktop/alpine-packages.txt) runs inside [host/desktop/sgl-alpine](../host/desktop/sgl-alpine) under unprivileged `bwrap`, which cannot own `org.bluez` on the system D-Bus or manage `/var/lib/bluetooth`.
2. **Unstaged post-`switch_root` QCA blobs**: `scripts/hw-boot.py` injects `qca/*` into `INITRD.GZ`, not into `/usr/lib/firmware/qca/` on the installed ext4 rootfs.

To add native BlueZ without breaking baseline v1.6/v1.8 Wi-Fi image contracts:

- [kas/yoga-83qr-wireless.yml](../kas/yoga-83qr-wireless.yml): includes `kas/yoga-83qr-wifi.yml`, appends `DISTRO_FEATURES:append = " bluetooth"`, enables `PACKAGECONFIG:append:pn-bluez5 = " readline systemd tools"`, and appends `bluez5 bluez5-noinst-tools util-linux-rfkill iw wireless-regdb-static` to both `sgl-yoga-wifi` and `sgl-yoga-luks-desktop` while keeping `kas/yoga-83qr-wifi.yml` and `sgl-yoga-wifi.bb` unmodified.
- [meta-sgl-lenovo-glymur/recipes-core/images/sgl-yoga-wireless-bt.inc](../meta-sgl-lenovo-glymur/recipes-core/images/sgl-yoga-wireless-bt.inc): reusable `.inc` fragment providing the same `IMAGE_INSTALL` additions plus `sgl_yoga_wireless_bt_check` (`ROOTFS_POSTPROCESS_COMMAND`), verifying `bluetoothctl`, `rfkill`, `iw`, `bluetooth.service`, `regulatory.db{,.p7s}`, `bluetoothd`, and `bluetooth.conf` while keeping proprietary `linux-firmware` blobs out of Git and the image recipe.

### Host Utilities & Power-Save Profile

The host assets live under [host/wireless/](../host/wireless/README.md):

| Artifact | Target Path | Purpose |
| --- | --- | --- |
| `host/wireless/90-sgl-wifi-ps.conf` | `/etc/NetworkManager/conf.d/90-sgl-wifi-ps.conf` | Sets `wifi.powersave = 2` (low-latency / MHI+L1SS stability; set to `3` for battery savings) |
| `host/wireless/sgl-wireless-diag` | `/usr/local/bin/sgl-wireless-diag` | Privacy-safe diagnostics (`--check`, `--logs`) for kernel built-ins, `rfkill`, PCIe4/MHI/ASPM, `iw reg get`, NetworkManager, `uart14`/`hci0`/BlueZ, and firmware |
| `host/wireless/sgl-bt-setup` | `/usr/local/bin/sgl-bt-setup` | Bluetooth helper (`status`, `stage-qca <dir>`, `enable`, `smoke`, `scan`, `pair <MAC>`, `reload-fw`) |

## 4. Verification Status

### Verified in Repo / Host Toolchain

- **Base board integrity**: `hardware/glymur-lenovo-yoga-slim7x.dts` matches the pinned upstream Linux v7.4 SHA-256 (`daa28046...`).
- **DT overlay & safety checks**: `cpp-13` + `dtc` + `fdtoverlay` merges `hardware/overlays/yoga-83qr-wcn7850-tune.dtso` onto the Mahua-adapted v7.4 base DTB; `scripts/audit-v12.py` (12-CPU topology, GPIO 65 reservation, 0 dual-enabled shared addresses) and `scripts/check-wireless-dt.py` pass; critical thermal trips remain `<= 115000` mC.
- **Yocto/kas & rootfs hook tests**: `tests/test_wireless_wcn7850.py` validates `kas/yoga-83qr-wireless.yml` and runs `sgl_yoga_wireless_bt_check` from `sgl-yoga-wireless-bt.inc` against synthetic rootfs fixtures (passing when complete, failing when `bluetoothd`, `bluetooth.conf`, or `bluetooth.service` is missing).
- **Host script & unit tests**: `tests/test_wireless_wcn7850.py` also exercises synthetic negative/positive `check-wireless-dt.py` audits, live `cpp-13` + `dtc` + `fdtoverlay` + `audit-v12` + `check-wireless-dt.py` CLI validation, `kernel/wireless-wcn7850.txt` symbol hygiene, `sh -n`/`bash -n` syntax checks, and CLI behavior of `sgl-wireless-diag` and `sgl-bt-setup`.

### Not Yet Verified (Requires Physical Yoga 83QR Hardware or Full Yocto Build)

- **Yocto/kas image build**: BitBake has **not** been run with `kas/yoga-83qr-wireless.yml` on this branch; only static config checks and synthetic rootfs hook tests ran.
- **Physical Yoga 83QR boot with `yoga-83qr-wcn7850-tune.dtso`**: Wakeup properties and `t-power-on-us = <100>` on `&pcie4_port0`, plus MHI/L1SS stability under `90-sgl-wifi-ps.conf` (`wifi.powersave = 2` vs `3`), have **not** been tested on physical hardware.
- **Native BlueZ & post-`switch_root` `hci_qca` reload**: `sgl-bt-setup` (`enable`, `smoke`, `scan`, `pair`, `reload-fw`) and `sgl-wireless-diag` have **not** been executed on physical Yoga 83QR hardware.
