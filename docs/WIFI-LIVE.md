# v1.6 Xfce Wi-Fi trial for Yoga 83QR

This experiment tests the internal WCN7850 on the 12-core X2E-80-100 in RAM. It does not install SGL or change the v1.5 dual-boot system. The owner later [reported Wi-Fi internet access in SGL](HARDWARE-TRIAL.md#v18-on-the-physical-yoga). The exact live image was not recorded. Retest after installation and check display stability. The v1.3 loss of video with three PCIe controllers active remains unexplained.

## Scope

- The original Mahua board is pinned by SHA-256. Only the SSD, cellular controller and their two PHY nodes change from enabled to disabled. PCIe4 retains its original PHY, WCN7850 supplies and Wi-Fi endpoint.
- The ARM64 kernel includes ath12k, the QCOM WCN power sequencer, MHI, QMI, QRTR, mac80211 and cfg80211. The kernel omits NVMe and loadable modules. The temporary login checks the board and rejects block devices or unexpected PCI domains.
- The [Linux wireless documentation](https://wireless.docs.kernel.org/en/latest/en/users/drivers/ath12k.html) covers WCN7850. The local builder verifies the [upstream files](https://gitlab.com/kernel-firmware/linux-firmware/-/tree/e08b01ffbcfea57ec1ce97ed20f11520cc09a906/ath12k/WCN7850/hw2.0) by length and Git object ID and checks the board table for PCI 17cb:1107, subsystem 17aa:e0e9, QMI 2/255. The hardware supplies the QMI IDs. No ID or regulatory override is applied.
- The initramfs and desktop both contain the radio files, notice, license and signed regulatory database. These are loaded into memory. The build does not flash the device. Card firmware, personal logs and the firmware-bearing ISO stay out of Git.
- The SGL Xfce desktop adds NetworkManager, its Wi-Fi plugin, wpa_supplicant, polkit, nmcli and nmtui. The trial does not enable Bluetooth, cellular or a persistent connection store.

## Build on the existing WSL host

Use the original unprivileged ARM64 build account and the cached v1.2 and v1.3 inputs in `~/sgl-83qr-build`. The script checks the source revision, the kernel configuration and the input hashes. A new build from a clean checkout uses `bash scripts/wifi-wsl all`. To start the kernel and desktop separately, run `bash scripts/wifi-wsl components`. Run `bash scripts/wifi-finish` in a second window to verify firmware while Yocto runs and queue packaging. If the packaging phase needs to be repeated, use `bash scripts/wifi-wsl package`.

The first VM uses a temporary init and a pinned virtual kernel with no disk or network device. It checks the Xfce login environment, NetworkManager and nmcli. The firmware tests separately load the hardware kernel, board and initramfs up to the EFI stub handoff. Neither test can prove radio function or hardware boot. After successful checks the build exports `SGL-83QR-v1.6-Xfce-wifi-live.iso`, its SHA-256 and `wifi-results.json` to a new directory under `work/`.

## Hardware check after the image is verified

Keep the v1.5 installer available. Use a spare USB drive if possible. Writing an image replaces the selected USB's contents. The trial identifies itself as **v1.6 Xfce Wi-Fi trial**. If a screen offers installation, formatting or erasure, stop and verify the medium.

1. At `WIFI-RAM-PASS`, press Enter and set a temporary local password. Log in as `yoga`. All session changes disappear after shutdown.
2. In Xfce Terminal run `sgl-wifi`. Give the radio 30 seconds if needed. Record whether the WCN7850, its driver and a wireless PHY appear and whether NetworkManager is active.
3. Use `nmtui` and **Activate a connection** to join your own network. If the GUI asks for administrator rights, use `nmcli --ask device wifi connect "YOUR_SSID" private yes` with your network name. Enter the password only at the local prompt.
4. Run `sgl-wifi check` to verify the connected Wi-Fi state and try a DNS lookup for example.com. This does not prove unrestricted internet access. Check that keyboard input, display and shutdown still work. Share only the status output. Do not send passwords, nearby network lists or unfiltered logs.

A successful Wi-Fi-only run is followed by a separate combined PCIe4 and PCIe5 trial of the [full installer](FULL-XFCE.md). Preserve Windows and the unformatted SGL reservation during this test.
