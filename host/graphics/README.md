# Graphics, Video Codec & CDSP FastRPC Diagnostics

Host-side diagnostic scripts for verifying the Lenovo Yoga Slim 7x Gen 11 (83QR / Mahua) Adreno X2-85 GPU, Iris V4L2 video codec, CDSP FastRPC NPU, and XFCE/Moonlight safe fallback behavior.

| File | Installed as | Purpose |
| --- | --- | --- |
| `sgl-gpu-check` | `/usr/local/bin/sgl-gpu-check` (755) | Checks DT GPU/GMU/video clocks, DRM `msm`, `gen80100_sqe.fw`, Freedreno/Turnip, Iris V4L2, and XFCE/Moonlight fallback |
| `sgl-cdsp-check` | `/usr/local/bin/sgl-cdsp-check` (755) | Checks DT `remoteproc_cdsp`/`fastrpc` `compute-cb` nodes, `remoteproc` state, CDSP firmware, `/dev/fastrpc-*`, and `/dev/dma_heap/*` |

## What `sgl-gpu-check` inspects

- **Device Tree identity**: checks `/sys/firmware/devicetree/base/soc@0/gpu@3d00000` (`qcom,adreno-44060000` for Mahua Adreno X2-85 vs `qcom,adreno-44070001` on Glymur), `gmu@3d6c000` (`qcom,adreno-gmu-x285.0`), `clock-controller@aaf0000` (`videocc`), and `clock-controller@15220000` (`av1ecc`).
- **DRM `msm` & Iris V4L2**: inspects `/sys/class/drm/card*` and `/sys/class/drm/renderD*` driver bindings and `/dev/dri/*` read/write permissions, plus `/sys/class/video4linux/video*` codec nodes.
- **Adreno firmware**: checks `/usr/lib/firmware`, `/lib/firmware`, and `firmware_class.path` for `qcom/gen80100_sqe.fw` (or `gen80100_sqe.fw`).
- **Freedreno / Turnip user-space**: checks `/opt/alpine` (and native `/usr`) for `usr/lib/dri/msm_dri.so`, `usr/share/vulkan/icd.d/freedreno_icd*.json`, and `lvp_icd*.json`, and runs `vulkaninfo --summary` and `glxinfo -B` (when `DISPLAY` is set) safely with a timeout.
- **XFCE & Moonlight safe fallback**: checks `/etc/X11/xorg.conf.d/20-yoga.conf` (`Driver "modesetting"`, `Option "AccelMethod" "none"`) and `/usr/local/bin/sgl-moonlight` (`QT_QUICK_BACKEND software`). Reports `HW_ACCEL_READY` only when `msm` DRM render nodes, `gen80100_sqe.fw`, and Freedreno/Turnip are all present; otherwise reports `SAFE_SOFTWARE_FALLBACK`.

Run with `--require-hw` to return exit code `1` when hardware acceleration prerequisites are incomplete.

## What `sgl-cdsp-check` inspects

- **Device Tree topology**: inspects `/sys/firmware/devicetree/base/soc@0/remoteproc@32300000` and `glink-edge/fastrpc` `compute-cb@*` child nodes (expected 11 non-secure contexts: `1..8`, `c`, `d`, `e`, with `compute-cb@9` omitted).
- **Remoteproc state**: reads `/sys/class/remoteproc/remoteproc*/name`, `state`, and `firmware` to check whether CDSP (`32300000` / `cdsp`) is `running`.
- **CDSP firmware**: checks firmware search paths for the board DTS entries `qcom/glymur/LENOVO/83QR/qccdsp8480.mbn` and `qcom/glymur/LENOVO/83QR/cdsp_dtbs.elf`.
- **Device nodes**: inspects `/dev/fastrpc-*` and `/dev/dma_heap/*` permissions and reports `CDSP_FASTRPC_READY` vs `CDSP_NOT_READY`.

Run with `--require-cdsp` to return exit code `1` when CDSP remoteproc is not `running` or `/dev/fastrpc-*` is absent.

## Proprietary firmware note

No proprietary Qualcomm firmware binaries (`.fw`, `.mbn`, `.elf`, `.bin`) are included in this repository. Firmware files (`gen80100_sqe.fw`, `qccdsp8480.mbn`, `cdsp_dtbs.elf`, and any required GMU/Iris firmware) must be provisioned separately into `/usr/lib/firmware` on the target system.

## Alpine packages for GPU/Vulkan/Video diagnostics

For Freedreno/Turnip, Vulkan, and V4L2/VA-API inspection inside `/opt/alpine`, install the corresponding Alpine packages (for example `mesa-dri-gallium`, `mesa-vulkan-freedreno`, `mesa-vulkan-swrast`, `vulkan-loader`, `vulkan-tools`, `mesa-egl`, `libva`, `libva-utils`, `v4l-utils`) rather than relying solely on `mesa-dri-gallium` and `mesa-utils`.

## Verification status

- **Verified locally (static/mocked)**: shell syntax (`sh -n`, `bash -n`) and mock-sysfs/mock-dev/mock-firmware smoke tests for both `sgl-gpu-check` and `sgl-cdsp-check`, plus repository-level `verify_branch.py` checks (`dtc`, `fdtoverlay`, `audit-v12`, and `unittest`).
- **Not yet verified on hardware**: physical Lenovo Yoga Slim 7x Gen 11 (83QR / Mahua) runtime output against live `msm` DRM, Adreno X2-85 firmware loading, Turnip/Freedreno rendering, Moonlight hardware video decoding, and live CDSP FastRPC execution.
