# USB-C UCSI, DisplayPort Alt-Mode & Dock Enablement (Yoga 83QR)

**Prepared on branch `feat/compat-ucsi-usbc-dp-dock` for the Lenovo Yoga Slim 7x Gen 11 (83QR / `qcom,mahua`).**

> **Verification boundary:** Static checks, Device Tree compilation and `fdtoverlay` merging against the pinned Linux v7.4 base, `audit-v12` and USB-C graph checks, unified-diff / `--fuzz=0` patch dry-run against upstream `ucsi_glink.c`, host script syntax checks, and mock-`xrandr` / mock-sysfs unit tests pass in this workspace. **Physical Yoga 83QR hardware testing** of the `PPM init failed` fix, live DisplayPort Alt-Mode link training across all three ports, and the Dell WD19 dock has **not yet been executed**.

---

## Background & `PPM init failed` Root-Cause Analysis

In the first [hardware kernel trial](HARDWARE-KERNEL.md) (recorded in [hw-build.json](results/hw-build.json)), SOCCP `remoteproc` started and `BATTERY_QCOM_BATTMGR` reported battery charge, power, temperature, and cycle count, while USB-C UCSI failed with `PPM init failed` (subsequently suppressed from desktop notifications in [sgl-kerrors](../host/console/sgl-kerrors)) and no `/sys/class/typec/port*` entries appeared. A later Dell WD19 test in that kernel saw downstream USB hubs and a Logitech receiver work while Ethernet and audio lacked drivers and external displays remained untested.

Comparing the pinned Linux v7.4 board tree ([glymur-lenovo-yoga-slim7x.dts](../hardware/glymur-lenovo-yoga-slim7x.dts)), SGL's kernel configuration ([yoga83qr.cfg](../kernel/yoga83qr.cfg), [disabled-symbols.txt](../kernel/disabled-symbols.txt)), and upstream `master` identified four concrete issues addressed on this branch:

1. **Missing `CONFIG_USB_ROLE_SWITCH=y` alongside `CONFIG_USB_DWC3_HOST=y`:**
   `glymur.dtsi` sets `usb-role-switch;` on `usb_0`, `usb_1`, and `usb_2`, while SGL forces `CONFIG_USB_DWC3_HOST=y` and bans `CONFIG_USB_DWC3_DUAL_ROLE` and `CONFIG_USB_GADGET`. [usbc-dock.txt](../kernel/usbc-dock.txt) (wired into [hw-kernel.py](../scripts/hw-kernel.py) alongside [hardware.txt](../kernel/hardware.txt)) enables `USB_ROLE_SWITCH` independently alongside `TYPEC_UCSI`, `UCSI_PMIC_GLINK`, `TYPEC_DP_ALTMODE`, the QMP/eUSB2 PHY drivers, the DRM DP helpers (including `DRM_DISPLAY_DP_AUX_CHARDEV`), `USB_RTL8152` / `USB_NET_AX88179_178A` / `USB_NET_CDCETHER` / `USB_NET_CDC_NCM`, `SND_USB_AUDIO`, and `SND_SOC_HDMI_CODEC`.

2. **Missing `UCSI_USB4_IMPLIES_USB` quirk and silent `ucsi_register()` failure handling in `ucsi_glink.c`:**
   In upstream `drivers/usb/typec/ucsi/ucsi_glink.c`, `"qcom,glymur-pmic-glink"` uses `quirk_sm8450` (`UCSI_DELAY_DEVICE_PDOS`), omitting `UCSI_USB4_IMPLIES_USB` (which `qcom,x1e80100-pmic-glink` sets). Additionally, `pmic_glink_ucsi_register()` previously called `ucsi_register(ucsi->ucsi)` without checking its return code and unconditionally set `ucsi->ucsi_registered = true`, hiding transient SOCCP readiness errors and skipping retries.
   [0004-ucsi-glink-glymur-quirks.patch](../kernel/patches/0004-ucsi-glink-glymur-quirks.patch) adds `quirk_glymur = UCSI_DELAY_DEVICE_PDOS | UCSI_USB4_IMPLIES_USB`, retries `ucsi_register()` up to 3 times (`PMIC_GLINK_UCSI_INIT_RETRIES`, 500 ms delay while `pd_running` stays true) on `-ETIMEDOUT` / `-EAGAIN` / `-ECONNRESET`, and logs GLINK read/write ack status codes and PPM init errors.

3. **Device Tree defects in the pinned Linux v7.4 Yoga 83QR DTS:**
   - **Disabled parent PMIC on Port 2 (`smb2370_l_e2`):** `smb2370.dtsi` marks `smb2370_l_e2: pmic@b` as `status = "disabled";`, and the v7.4 board DTS only enabled its child `&smb2370_l_e2_eusb2_repeater`, leaving `pmic@b` disabled so the repeater could not probe via SPMI.
   - **Inverted QMP PHY supplies:** The v7.4 board DTS swapped the 0.9 V `vdda-phy-supply` and 1.2 V `vdda-pll-supply` rails on `usb_0_qmpphy`, `usb_1_qmpphy`, and `usb_2_qmpphy`, and assigned `vreg_l1c_e1` instead of `vreg_l4f_e1` to `usb_2_qmpphy` `refgen-supply` (fixed in upstream `master` `glymur-cob.dtsi`).
   - **Missing `snps,resume-hs-terminations` and incomplete DP Alt-Mode overlay wiring:** [yoga-83qr-usbc-dp-altmode.dtso](../hardware/overlays/yoga-83qr-usbc-dp-altmode.dtso) enables `&smb2370_l_e2`, adds `snps,resume-hs-terminations;` and `usb-role-switch;` on `usb_0..2`, corrects all three QMP PHY supplies, asserts `mode-switch;` and `orientation-switch;` on `usb_0..2_qmpphy`, and reinforces the Type-C HS/SS and DisplayPort Alt-Mode endpoints (`mdss_dp0/1/2` ↔ `usb_{0,1,2}_qmpphy` `port@2`) while keeping [glymur-lenovo-yoga-slim7x.dts](../hardware/glymur-lenovo-yoga-slim7x.dts) untouched.

4. **USB4 / Thunderbolt scope with `CONFIG_USB4=n`:**
   `CONFIG_PCI` is disabled in the v1 RAM baseline ([disabled-symbols.txt](../kernel/disabled-symbols.txt)) and enabled in [install-kernel.py](../scripts/install-kernel.py) / [hw-kernel.py](../scripts/hw-kernel.py) only for NVMe and WCN7850 Wi-Fi; `CONFIG_USB4` remains explicitly disabled in `hw-kernel.py` (`OFF`) and [yoga-83qr-usbc-dock.cfg](../meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-usbc-dock.cfg). USB4/Thunderbolt docks such as USB4 hubs or Dell docks therefore fall back to USB 3.2 + DisplayPort Alt-Mode, relying on `UCSI_USB4_IMPLIES_USB` so USB data is still enumerated when the SOCCP PPM reports a USB4 partner without the standard USB flag.

---

## Port & Endpoint Topology

Unlike `x1e80100-lenovo-yoga-slim7x.dts` (which uses discrete `parade,ps8830` I2C retimers), the Yoga 83QR (`glymur` / `mahua`) performs Type-C orientation and DP Alt-Mode lane muxing directly inside the three SoC QMP combo PHYs:

| Physical Port | `pmic-glink` Connector | DWC3 Controller | eUSB2 Repeater (SPMI2) | QMP Combo PHY (`port@2` DP input label) | DisplayPort Controller |
| --- | --- | --- | --- | --- | --- |
| Port 0 (left, display-adjacent) | `connector@0` (`reg = <0>`) | `usb_0` (`usb@a600000`) | `smb2370_j_e2` (`pmic@9`) | `usb_0_qmpphy` (`phy@fd5000`, `usb_dp_qmpphy_dp_in`) | `mdss_dp0` (`af54000`) |
| Port 1 (left, user-adjacent) | `connector@1` (`reg = <1>`) | `usb_1` (`usb@a800000`) | `smb2370_k_e2` (`pmic@a`) | `usb_1_qmpphy` (`phy@fde000`, `usb_1_qmpphy_dp_in`) | `mdss_dp1` (`af5c000`) |
| Port 2 (right) | `connector@2` (`reg = <2>`) | `usb_2` (`usb@a000000`) | `smb2370_l_e2` (`pmic@b`) | `usb_2_qmpphy` (`phy@88e1000`, `usb_2_qmpphy_dp_in`) | `mdss_dp2` (`af64000`) |

---

## Branch Deliverables

| File | Purpose |
| --- | --- |
| [kernel/usbc-dock.txt](../kernel/usbc-dock.txt) | Built-in Kconfig symbol list wired into [scripts/hw-kernel.py](../scripts/hw-kernel.py) for SOCCP/PMIC GLINK, UCSI, `USB_ROLE_SWITCH`, QMP/eUSB2 PHYs, `DRM_MSM_DP`, DP AUX, `USB_RTL8152`/USB net, and USB/DP audio. |
| [meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-usbc-dock.cfg](../meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-usbc-dock.cfg) | Matching `.config` fragment synced with `kernel/usbc-dock.txt` for external `merge_config.sh` builds (BitBake keeps `PREFERRED_PROVIDER_virtual/kernel = "linux-dummy"`). |
| [scripts/hw-kernel.py](../scripts/hw-kernel.py) | Hardware kernel builder consuming `kernel/hardware.txt`, `kernel/usbc-dock.txt`, and `kernel/patches/*.patch` while keeping `USB4` and USB gadget modes disabled. |
| [kernel/patches/0004-ucsi-glink-glymur-quirks.patch](../kernel/patches/0004-ucsi-glink-glymur-quirks.patch) | Adds `quirk_glymur` (`UCSI_DELAY_DEVICE_PDOS \| UCSI_USB4_IMPLIES_USB`), `ucsi_register()` retry/error logging, and GLINK ack error warnings in `ucsi_glink.c`. |
| [hardware/overlays/yoga-83qr-usbc-dp-altmode.dtso](../hardware/overlays/yoga-83qr-usbc-dp-altmode.dtso) | Device Tree overlay enabling `smb2370_l_e2`, fixing QMP PHY supplies, adding `snps,resume-hs-terminations`, and wiring `connector@0..2` / QMP PHY / `mdss_dp0..2`. |
| [scripts/check-usbc-graph.py](../scripts/check-usbc-graph.py) | Standalone DTB verifier confirming `audit-v12` invariants, symmetric `connector@0..2` ↔ `usb_0..2_dwc3_hs` / `usb_0..2_qmpphy_out` graphs, and `smb2370_j/k/l_e2` enablement. |
| [kas/yoga-83qr-dock.yml](../kas/yoga-83qr-dock.yml) | Kas profile overlay adding `alsa` and runtime dock packages (`xrandr`, `usbutils`, `alsa-utils`, `ethtool`) on top of `kas/yoga-83qr-wifi.yml`. |
| [host/dock/sgl-dock-display](../host/dock/sgl-dock-display) | POSIX `sh` helper managing `xrandr` `extend`/`mirror`/`external`/`internal` layouts while restoring internal `eDP` as primary if externals unplug. |
| [host/dock/sgl-usbc-diag](../host/dock/sgl-usbc-diag) | Read-only audit of SOCCP, `pmic_glink`, `/sys/class/typec`, `usb_role`, QMP PHYs, `smb2370`, DRM connectors, `r8152` Ethernet, ALSA USB audio, and `dmesg` (`--strict` exits non-zero on `[FAIL]`). |
| [host/dock/sgl-dock-display.service](../host/dock/sgl-dock-display.service) | Oneshot systemd unit running `sgl-dock-display --udev` asynchronously after udev DRM/Type-C hotplug events settle. |
| [host/dock/90-sgl-dock.rules](../host/dock/90-sgl-dock.rules) | Udev rules dispatching `systemctl --no-block start sgl-dock-display.service` on `drm` `HOTPLUG=1` and `typec_partner` removal. |
| [host/dock/README.md](../host/dock/README.md) | Installation, XFCE `XF86Display` binding, and removal instructions for `host/dock/`. |
| [tests/test_usbc_dock.py](../tests/test_usbc_dock.py) | Unit tests for `check-usbc-graph.py`, `cpp-13` + `dtc` + `fdtoverlay` + `audit-v12.py`, patch unified-diff structure and `--fuzz=0` dry-run, Kconfig/kas policy, and mock-`xrandr`/mock-sysfs host helper runs. |
| [docs/USBC-DOCK.md](USBC-DOCK.md) | Root-cause analysis, port topology, offline verification commands, and physical Yoga 83QR test plan. |

---

## Offline Build & Verification Commands

To compile the overlay against the Mahua-adapted v7.4 board DTS ([mahua.py](../scripts/mahua.py)) and verify the merged DTB (using temporary files outside the Git tree):

```sh
# 1. Adapt the pinned v7.4 board DTS to Mahua (12-core X2E-80-100), compile, and merge overlay
LINUX_V74=${LINUX_V74:-$HOME/sgl-swarm/upstream-ref/v7.4}
QCOM_DTS="$LINUX_V74/arch/arm64/boot/dts/qcom"
LINUX_INC="$LINUX_V74/include"

python3 -c 'import runpy, pathlib; m = runpy.run_path("scripts/mahua.py"); pathlib.Path("/tmp/mahua-base.dts").write_text(m["adapt"](pathlib.Path("hardware/glymur-lenovo-yoga-slim7x.dts").read_text()))'
cpp-13 -nostdinc -I hardware -I "$QCOM_DTS" -I "$LINUX_INC" -undef -D__DTS__ \
    -x assembler-with-cpp /tmp/mahua-base.dts -o /tmp/base.pp
dtc -I dts -O dtb -@ -i "$QCOM_DTS" -i hardware -b 0 -o /tmp/base.dtb /tmp/base.pp

cpp-13 -nostdinc -I hardware/overlays -I "$QCOM_DTS" -I "$LINUX_INC" -undef -D__DTS__ \
    -x assembler-with-cpp hardware/overlays/yoga-83qr-usbc-dp-altmode.dtso -o /tmp/ov.pp
dtc -I dts -O dtb -@ -i "$QCOM_DTS" -i hardware/overlays -o /tmp/ov.dtbo /tmp/ov.pp

fdtoverlay -i /tmp/base.dtb -o /tmp/merged.dtb /tmp/ov.dtbo

# 2. Verify USB-C connector symmetry, SMB2370 enablement, and Mahua safety invariants
python3 scripts/check-usbc-graph.py /tmp/merged.dtb
```

To run the repository test suite (tests that require `cpp-13`/`dtc`/`fdtoverlay` or `upstream-ref` skip automatically if those tools are absent):

```sh
python3 -m unittest discover -s tests
python3 -m unittest tests/test_usbc_dock.py -v
```

---

## Physical Yoga 83QR Test Procedure (Unverified — Run on Target Hardware)

Before testing on the Yoga 83QR, keep recovery media (such as the v1.8 USB stick or `images/sgl-83qr-recovery`) at hand and back up the existing `SGL.EFI`, `YOGA.DTB`, and `INITRD.GZ` on the EFI partition. Install the host helpers from [host/dock/README.md](../host/dock/README.md) (`sgl-dock-display`, `sgl-usbc-diag`, `sgl-dock-display.service`, `90-sgl-dock.rules`).

### 1. UCSI & Type-C Baseline (All Ports Unplugged)

Boot the kernel built with [usbc-dock.txt](../kernel/usbc-dock.txt), [0004-ucsi-glink-glymur-quirks.patch](../kernel/patches/0004-ucsi-glink-glymur-quirks.patch), and the merged `YOGA.DTB`, then run:

```sh
sudo sgl-usbc-diag --strict
```

Confirm:
- `remoteproc` for `soccp` is `running` and `pmic_glink` auxiliary clients are bound.
- `/sys/class/typec/port0`, `port1`, and `port2` are all registered.
- `dmesg` does **not** contain `PPM init failed` or `UCSI PPM init timed out` (if retries were needed, `UCSI PPM init succeeded on attempt N/3` is logged).
- `devices_deferred` has no stuck `usb`, `phy`, `ucsi`, `dp`, or `smb2370` entries.

### 2. DisplayPort Alt-Mode Verification (Per Port: 0, 1, 2)

Test each of the three Type-C ports individually (left display-adjacent = `port0`, left user-adjacent = `port1`, right = `port2`) with a direct USB-C DP Alt-Mode monitor or USB-C-to-DP adapter, in **both** plug orientations (normal and flipped):

1. Run `sgl-usbc-diag` and verify:
   - `/sys/class/typec/portN/orientation` updates (`normal` / `reverse`).
   - `/sys/class/typec/portN-partner/` appears with an alt-mode entry `svid=ff01` (`active=yes`).
   - `/sys/class/drm/card*-DP-*` reports `status=connected` with valid modes.
2. Check X11 / XFCE output detection and layouts:
   ```sh
   sgl-dock-display status
   sgl-dock-display extend
   sgl-dock-display mirror
   sgl-dock-display external
   ```
3. **Unplug safety check:** While `external` mode is active (internal `eDP` off), unplug the USB-C cable and verify that `90-sgl-dock.rules` dispatches `sgl-dock-display.service` (`sgl-dock-display --udev`) and brings the internal `eDP` panel back on as primary.
4. Check `dmesg` for any `phy poweron failed` or `max v_level reached` DP link training errors.

### 3. Dell WD19 Dock Verification

Attach the Dell WD19 dock (testing both left ports and the right port, plus USB-C PD charging if applicable):

1. **Type-C & USB Enumeration (`sgl-usbc-diag --strict`):**
   - Verify PD negotiation (`power_operation_mode=usb_power_delivery`, `supports_usb_power_delivery=yes`), `ff01` DP Alt-Mode active, and USB 3.x / USB 2.0 downstream hubs enumerated under `/sys/bus/usb/devices/`.
   - Confirm USB devices (keyboard/mouse/storage) work even if the dock negotiates a USB4/TBT-capable partner identity (`UCSI_USB4_IMPLIES_USB`).
2. **Multi-Display / MST:**
   - Connect one and then two external monitors to the Dell WD19 DisplayPort / HDMI outputs.
   - Verify MST outputs (`DP-*-*`) appear in `xrandr --query` and `sgl-dock-display status`, and test `sgl-dock-display extend` across `eDP` + external monitors.
3. **Dock Ethernet (`r8152`):**
   - Plug an Ethernet cable into the WD19 RJ45 port and verify a network interface bound to `r8152` appears with `carrier=1`, acquires a DHCP lease, and passes traffic.
4. **Dock Audio (USB Audio & DisplayPort Audio):**
   - Check `/proc/asound/cards` and `aplay -l` for the WD19 USB audio device (`snd_usb_audio`) and DP audio (`SND_SOC_HDMI_CODEC`) when connected to an audio-capable monitor.
   - Test playback on the dock 3.5 mm headset/line-out jack and over DisplayPort audio.
5. **Hot-Unplug Recovery:**
   - Disconnect the WD19 dock while monitors, Ethernet, and audio are active; confirm the internal `eDP` remains usable and re-plugging re-enumerates the dock without kernel panics or stuck `devices_deferred`.

---

## Verification Status Summary

| Check | Status | Notes |
| --- | --- | --- |
| Base `glymur-lenovo-yoga-slim7x.dts` vs. `check-usbc-graph.py` | **Fails as expected** | `smb2370_l_e2` (`pmic@b`) is `disabled` in the pinned v7.4 board DTS. |
| `cpp-13` + `dtc` + `fdtoverlay` of `yoga-83qr-usbc-dp-altmode.dtso` | **Passed** | Compiles cleanly against `upstream-ref/v7.4`; merged DTB passes `check-usbc-graph.py` and `audit-v12.py`. |
| `0004-ucsi-glink-glymur-quirks.patch` diff & `--fuzz=0` dry-run | **Passed** | Valid unified diff; applies cleanly to `upstream-ref/master/drivers/usb/typec/ucsi/ucsi_glink.c`. |
| Host scripts (`sgl-dock-display`, `sgl-usbc-diag`, `sgl-dock-display.service`, `90-sgl-dock.rules`) | **Passed (offline)** | `sh -n` / `bash -n` and mock-`xrandr` / mock-sysfs `unittest` cases pass. |
| Full `unittest` suite (`python3 -m unittest discover -s tests`) | **Passed** | Run after final edits; optional published-image tests skipped when external artifacts are absent. |
| Physical Yoga 83QR boot (`ucsi_glink`, DP Alt-Mode, Dell WD19) | **Not yet tested** | Requires building `SGL.EFI` + merged `YOGA.DTB` and running the hardware steps above. |
