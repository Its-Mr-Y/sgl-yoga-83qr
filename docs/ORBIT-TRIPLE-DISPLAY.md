# Triple USB-C External Display & 0RB1T Orbital Research Workstation (Yoga 83QR)

This branch enables **3× external DisplayPort monitors over the Yoga Slim 7x Gen 11's three USB-C ports** and pairs them with a multi-monitor **`0RB1T` + `sgl-space-lab`** orbital research workstation workflow.

## Hardware Architecture (Verified Against Upstream `glymur.dtsi` & `glymur-cob.dtsi`)

The Snapdragon X2 Elite (`X2E-80-100` Mahua) display subsystem on the Lenovo 83QR provides **four independent DisplayPort controllers**:

| Controller | Physical Port | Dual MST Pixel Clocks in `glymur.dtsi` | Max Rate |
| --- | --- | --- | --- |
| `mdss_dp0` | Left USB-C (display-adjacent) | `DPTX0_PIXEL0` + `DPTX0_PIXEL1` | HBR3 (8.1 Gbps/lane) |
| `mdss_dp1` | Left USB-C (user-adjacent) | `DPTX1_PIXEL0` + `DPTX1_PIXEL1` | HBR3 (8.1 Gbps/lane) |
| `mdss_dp2` | Right USB-C | `DPTX2_PIXEL0` + `DPTX2_PIXEL1` | HBR3 (8.1 Gbps/lane) |
| `mdss_dp3` | Built-in OLED eDP (`samsung,atna40hq08`) | Single eDP | HBR3 (4 lanes) |

### Critical Upstream Bug Fixed by `yoga-83qr-triple-display.dtso`

Linux v7.4 `hardware/glymur-lenovo-yoga-slim7x.dts` had swapped 0.9 V PHY (`vdda-phy-supply`) and 1.2 V PLL (`vdda-pll-supply`) supplies on **all three** USB-C QMP combo PHYs (`usb_0_qmpphy`, `usb_1_qmpphy`, `usb_2_qmpphy`), gave `usb_2_qmpphy` a 0.912 V `refgen-supply` instead of 1.2 V, and left `smb2370_l_e2` disabled (blocking Port 2). Upstream Qualcomm Linux `master` (`glymur-cob.dtsi`) fixed all three ports. [hardware/overlays/yoga-83qr-triple-display.dtso](../hardware/overlays/yoga-83qr-triple-display.dtso) backports those exact upstream supply fixes and wires all three DP Alt-Mode endpoint graphs cleanly onto the pinned v7.4 Mahua base DTB without mutating regulator microvolts.

## Supported 3-Monitor Desk Cabling Topologies

1. **2-Cable Setup (`dock-2cable-mst`):** Dell WD19 dock on Left Port 0 driving **2 monitors via DP MST** (`mdss_dp0` dual pixel clocks) + power/Ethernet/USB, plus **1 direct USB-C → DisplayPort (or HDMI) cable** on Left Port 1 or Right Port 2.
2. **3-Cable Zero-MST Setup (`dock-3cable-sst` — Highest Linux `drm/msm` Reliability):** Dell WD19 on Left Port 0 (Monitor 1 + power/Ethernet/USB) + direct USB-C → DisplayPort cable on Left Port 1 (Monitor 2) + direct USB-C → DisplayPort cable on Right Port 2 (Monitor 3). Completely bypasses DP MST if `drm/msm` MST hits edge cases.
3. **3× High-Res Clamshell (`clamshell-3x`):** Disables the internal OLED (`eDP-1`) so all 6 DPU Layer Mixers serve external screens (with a hard black-screen guard refusing to disable `eDP-1` unless ≥ 1 external monitor is connected).
4. **Optional USB DisplayLink Fallback (`CONFIG_DRM_UDL`):** Included in `kernel/triple-display-orbit.txt` if you want a 3rd terminal/telemetry display over plain USB-3 through the dock.

## 0RB1T + `sgl-space-lab` Orbital Workstation

- **`host/orbit-workstation/sgl-triple-display`** — `xrandr` profile orchestrator (`auto`, `dock-2cable-mst`, `dock-3cable-sst`, `clamshell-3x`, `mobile`), MST failure detector, and DPU Layer-Mixer / HBR3 link bandwidth calculator (`--budget`).
- **`host/orbit-workstation/sgl-orbit-workstation`** — Launches `0RB1T` (`0rb1t serve 0rb1t.db 8080` + `0rb1t-desk` or Web view at `https://0rb1t.mr-y.dev`) on the Center monitor, `sgl-space-lab` / orbital research terminal on the Left monitor, and the live hardware telemetry bridge on the Right monitor.
- **`host/orbit-workstation/sgl-0rb1t-bridge.py`** — Zero-dependency Python bridge combining `0RB1T` HTTP status with Yoga 83QR connected DP displays, 12-core Cluster 0/1 frequencies, thermals, and battery wattage.

## Verification Performed (Offline Only)

- **Static / Compiler / FDT / Unit Tests:**
  - Verified `hardware/overlays/yoga-83qr-triple-display.dtso` compiles with `cpp-13` + `dtc 1.7.0`, applies via `fdtoverlay`, passes `audit-v12.py`, and passes `scripts/check-triple-display-dt.py` (which explicitly confirms the unmodified v7.4 base fails the swapped-rail check and the overlay-merged DTB passes on all three ports `dp0`/`dp1`/`dp2`).
  - Verified `tests/test_orbit_triple_display.py` plus all 206 existing tests pass with zero failures.
- **Not Yet Verified on Physical Hardware:**
  - **Not yet tested on the physical Lenovo Yoga Slim 7x Gen 11 (83QR) or Dell WD19 dock.**
  - Physical testing should validate: (a) UCSI/Type-C hotplug & DP Alt-Mode training on Ports 0, 1, and 2 (preferring native USB-C → DisplayPort cables first); (b) whether `drm/msm` on Linux v7.4 exposes both MST streams on the Dell WD19 (`dock-2cable-mst`) or requires `dock-3cable-sst`; and (c) DPU mixer behavior under 3× 1440p vs 3× 4K60 clamshell.
