# Mahua Adreno X2-85 GPU, Iris Video Codec & CDSP FastRPC Enablement

**Branch `feat/compat-gpu-adreno-video-cdsp` — static and mocked host checks pass; physical Lenovo Yoga Slim 7x Gen 11 (83QR) hardware testing is not yet run.**

This document covers the Device Tree overlay, built-in kernel configuration fragment, DTB verification tooling, firmware prerequisites, and test plan for enabling the **Adreno X2-85 GPU**, **Iris V4L2 / AV1E video clocks**, and **CDSP FastRPC NPU** on the 12-core Mahua (`X2E-80-100`) Lenovo Yoga Slim 7x Gen 11 (`83QR`).

## 1. Scope and Repository Files

| Artifact | Purpose |
| --- | --- |
| [`hardware/overlays/yoga-83qr-gpu-media-cdsp.dtso`](../hardware/overlays/yoga-83qr-gpu-media-cdsp.dtso) | Linux v7.4 DT overlay setting Mahua GPU/GMU IDs, `videocc` sleep clock, `av1ecc`, and CDSP FastRPC `compute-cb` nodes |
| [`kernel/gpu-media-cdsp.txt`](../kernel/gpu-media-cdsp.txt) | Built-in (`=y`) kernel symbols for `DRM_MSM`, `VIDEO_QCOM_IRIS`, `QCOM_FASTRPC`, `RPMSG_CHAR`, and `DMABUF_HEAPS` |
| [`meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-gpu-media.cfg`](../meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-gpu-media.cfg) | Full `CONFIG_*=y` Linux `v7.4+` Kconfig fragment (with `# CONFIG_MODULES is not set`) for external/Yocto kernel builds |
| [`kas/yoga-83qr-gpu-media.yml`](../kas/yoga-83qr-gpu-media.yml) | Composable `kas` overlay enabling `opengl`/`vulkan`, Mesa Freedreno/Turnip, and VA-API/V4L2 packages on desktop images only |
| [`scripts/check-gpu-cdsp-dt.py`](../scripts/check-gpu-cdsp-dt.py) | Pure-Python DTB validator checking Mahua root/GPU/GMU compatibles, GPU/GMU OPPs, `adreno_smmu`, and CDSP FastRPC `compute-cb` topology |
| [`host/graphics/sgl-gpu-check`](../host/graphics/sgl-gpu-check) | Target-side check for GPU/GMU/video DT nodes, `msm` DRM, `gen80100_sqe.fw`, Freedreno/Turnip, Iris V4L2, and XFCE/Moonlight fallback |
| [`host/graphics/sgl-cdsp-check`](../host/graphics/sgl-cdsp-check) | Target-side check for `remoteproc_cdsp` state, 83QR CDSP firmware, `/dev/fastrpc-*`, `/dev/dma_heap/*`, and DT `compute-cb` nodes |
| [`host/graphics/README.md`](../host/graphics/README.md) | Usage notes and Alpine package recommendations for target diagnostics |
| [`tests/test_gpu_media_cdsp.py`](../tests/test_gpu_media_cdsp.py) | Unit tests for `check-gpu-cdsp-dt.py`, `cpp-13` + `dtc` + `fdtoverlay` overlay merge, `audit-v12.py`, and mocked host scripts |

### Safety invariants preserved

- [`hardware/glymur-lenovo-yoga-slim7x.dts`](../hardware/glymur-lenovo-yoga-slim7x.dts) is **unmodified** (SHA-256 contract preserved).
- TLMM GPIO 65 (`<65 1>`, EC reset) reservation is untouched.
- Cluster 2 phantom PMICs (`pmic@3`, `pmic@8`, `pmic@9`) remain excluded by [`scripts/mahua.py`](../scripts/mahua.py).
- Thermal critical trip points and regulator microvolt bounds are unchanged.
- No proprietary firmware binaries, compiled `.dtb`/`.dtbo` blobs, or secrets are committed.

## 2. Device Tree Changes (`yoga-83qr-gpu-media-cdsp.dtso`)

1. **Mahua Adreno X2-85 GPU & GMU IDs**:
   - In pinned Linux `v7.4`, `arch/arm64/boot/dts/qcom/mahua.dtsi` lacks `&gpu` and `&gmu` overrides and therefore inherits Glymur's `qcom,adreno-44070001` and `qcom,adreno-gmu-x285.1` from `glymur.dtsi`.
   - The overlay sets `&gpu` to `compatible = "qcom,adreno-44060000", "qcom,adreno";` and `&gmu` to `compatible = "qcom,adreno-gmu-x285.0", "qcom,adreno-gmu";`, matching upstream `mahua.dtsi`.
   - Wholesale replacement of `v7.4/mahua.dtsi` with upstream `master/mahua.dtsi` is intentionally avoided because `master` pulls in `glymur-cob.dtsi` and renamed regulator labels incompatible with `v7.4` `hardware/glymur-lenovo-yoga-slim7x.dts`.
2. **Iris Video & AV1E Clocks**:
   - `&videocc` (`clock-controller@aaf0000`) adds `<&sleep_clk>` as its third clock input (matching upstream `49451b0c1b`).
   - `&soc` adds `av1ecc: clock-controller@15220000` (`compatible = "qcom,glymur-av1ecc"`, matching upstream `317a30a3e4`).
   - Note: Linux `v7.4` (and `master`) `glymur.dtsi` defines `videocc`, `av1ecc`, `video_mem`, and `av1_encoder_mem`, while the upstream `video-codec` (`qcom,glymur-iris`) DT node itself is not yet present in `v7.4` `glymur.dtsi`; enabling `VIDEO_QCOM_IRIS=y` and these clock nodes prepares the kernel and clock tree without altering the board DTS.
3. **CDSP FastRPC `compute-cb` Topology**:
   - Pinned Linux `v7.4` `glymur.dtsi` already includes upstream commit `59cfafdd42` for `remoteproc_cdsp` (`remoteproc@32300000`).
   - The overlay keeps the 11 non-secure `compute-cb` child nodes (`1..8`, `c`, `d`, `e`) with `dma-coherent` and exact `&apps_smmu` SIDs explicit, while omitting secure `compute-cb@9`.

## 3. Kernel Configuration (`kernel/gpu-media-cdsp.txt` & `.cfg`)

All symbols in [`kernel/gpu-media-cdsp.txt`](../kernel/gpu-media-cdsp.txt) and [`meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-gpu-media.cfg`](../meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-gpu-media.cfg) match 1-to-1 and are intended to be built in (`=y`), following SGL's `MODULES=n` policy (`# CONFIG_MODULES is not set`), including Kconfig prerequisites so `scripts/config` + `olddefconfig` preserves them:

- **Display / GPU**: `CLK_GLYMUR_DISPCC`, `CLK_GLYMUR_GPUCC`, `QCOM_LLCC`, `QCOM_OCMEM`, `PM_DEVFREQ`, `DEVFREQ_GOV_SIMPLE_ONDEMAND`, `DRM`, `DRM_MSM`, `DEV_COREDUMP`, `DRM_MSM_GPU_STATE`, `SYNC_FILE`, `PHY_QCOM_EDP`, `DRM_PANEL_SAMSUNG_ATNA33XC20`, `BACKLIGHT_CLASS_DEVICE`, `FW_LOADER`, `QCOM_MDT_LOADER`
- **Video Codec (Iris)**: `CLK_GLYMUR_VIDEOCC`, `CLK_GLYMUR_AV1ECC`, `MEDIA_SUPPORT`, `MEDIA_PLATFORM_SUPPORT`, `MEDIA_PLATFORM_DRIVERS`, `V4L_MEM2MEM_DRIVERS`, `VIDEO_DEV`, `V4L2_MEM2MEM_DEV`, `VIDEO_QCOM_IRIS`
- **CDSP FastRPC**: `REMOTEPROC`, `QCOM_Q6V5_COMMON`, `QCOM_Q6V5_PAS`, `QCOM_SYSMON`, `QCOM_PDR_HELPERS`, `QCOM_PD_MAPPER`, `QCOM_SMP2P`, `RPMSG`, `RPMSG_CHAR`, `RPMSG_QCOM_GLINK`, `RPMSG_QCOM_GLINK_SMEM`, `QCOM_FASTRPC`, `CMA`, `DMA_CMA`, `DMABUF_HEAPS`, `DMABUF_HEAPS_SYSTEM`, `DMABUF_HEAPS_CMA`

Note that [`kernel/hardware.txt`](../kernel/hardware.txt) (used by [`scripts/hw-kernel.py`](../scripts/hw-kernel.py)) already enables `CLK_GLYMUR_DISPCC`, `CLK_GLYMUR_GPUCC`, `QCOM_LLCC`, `QCOM_OCMEM`, `DRM_MSM`, `REMOTEPROC`, and `QCOM_Q6V5_PAS`, whereas the earlier `v1` baseline policy in [`kernel/disabled-symbols.txt`](../kernel/disabled-symbols.txt) excludes `DRM_MSM`, `REMOTEPROC`, and `QCOM_Q6V5_PAS`.

## 4. Firmware Prerequisites (Not Included in Repo)

Proprietary Qualcomm firmware binaries **must not be committed to Git** and must be provisioned separately into `/usr/lib/firmware` (or `/lib/firmware` / `firmware_class.path`) on the target Yoga rootfs:

| Subsystem | Required Firmware Path(s) | Effect When Missing |
| --- | --- | --- |
| **Adreno X2-85 GPU (SQE)** | `qcom/gen80100_sqe.fw` (or `gen80100_sqe.fw`) | `msm` GPU acceleration fails to initialize; desktop remains in safe software fallback |
| **CDSP / FastRPC NPU** | `qcom/glymur/LENOVO/83QR/qccdsp8480.mbn` and `qcom/glymur/LENOVO/83QR/cdsp_dtbs.elf` | `remoteproc_cdsp` stays offline; `/dev/fastrpc-*` nodes are not created |
| **GMU / Iris VPU** | Platform-specific GMU and Iris VPU firmware requested by `dmesg` on boot | GMU or `qcom-iris` video probe fails or falls back to CPU decode |

### Safe XFCE and Moonlight Fallback

By design, [`host/remote/sgl-moonlight`](../host/remote/sgl-moonlight) continues to set `QT_QUICK_BACKEND software` and `/etc/X11/xorg.conf.d/20-yoga.conf` uses `modesetting` with `AccelMethod "none"`. If firmware or Turnip/Freedreno user-space drivers are absent on a given rootfs, [`host/graphics/sgl-gpu-check`](../host/graphics/sgl-gpu-check) reports `SAFE_SOFTWARE_FALLBACK` (exit `0` unless `--require-hw` is passed) rather than breaking XFCE or Moonlight.

For GPU/Vulkan/V4L2 diagnostics inside `/opt/alpine`, ensure the Alpine rootfs includes `mesa-dri-gallium`, `mesa-vulkan-freedreno`, `mesa-vulkan-swrast`, `vulkan-loader`, `vulkan-tools`, `mesa-egl`, `libva`, `libva-utils`, and `v4l-utils` (currently [`host/desktop/alpine-packages.txt`](../host/desktop/alpine-packages.txt) only lists `mesa-dri-gallium`, `mesa-utils`, `moonlight-qt`, `bubblewrap`, etc.).

## 5. Testing Plan and Honest Verification Status

### Verified locally (static, DT overlay merge, and mocked host tests)

| Check | Result | Scope / Evidence |
| --- | --- | --- |
| Reference board DTS integrity | Pass | `hardware/glymur-lenovo-yoga-slim7x.dts` SHA-256 unchanged |
| Overlay compile + `fdtoverlay` | Pass | `cpp-13` + `dtc -@` + `fdtoverlay` onto `scripts/mahua.py`-adapted Linux `v7.4` base DTB |
| Merged DTB structural safety | Pass | `scripts/audit-v12.py` (12 CPUs, GPIO 65 reservation, 34 shared-address pairs with no dual enable) |
| Merged DTB GPU/GMU/CDSP checks | Pass | `scripts/check-gpu-cdsp-dt.py` verifies `qcom,adreno-44060000`, `qcom,adreno-gmu-x285.0`, OPPs, `adreno_smmu`, and 11 `compute-cb` nodes |
| Shell syntax & mocked host checks | Pass | `sh -n` / `bash -n` plus mocked `SGL_SYS_DIR`/`SGL_DEV_DIR`/`SGL_FW_DIR` runs for `sgl-gpu-check` (`SAFE_SOFTWARE_FALLBACK` + populated DT/FW/Mesa check) and `sgl-cdsp-check` (`CDSP_FASTRPC_READY` / `CDSP_NOT_READY`) |
| `kas` & Kconfig fragment checks | Pass (static) | `yoga-83qr-gpu-media.cfg` covers all `kernel/gpu-media-cdsp.txt` symbols (`=y`, no `=m`); `kas/yoga-83qr-gpu-media.yml` YAML parses and scopes packages to desktop targets |
| Full `unittest` suite | Pass | `python3 -m unittest discover -s tests` (including `tests/test_gpu_media_cdsp.py`) |

### Not yet verified (requires physical Yoga 83QR hardware + firmware / Yocto build)

1. **Kernel + merged DTB + Yocto `kas` build**: compile a hardware kernel with [`meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-gpu-media.cfg`](../meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-gpu-media.cfg) enabled, merge `yoga-83qr-gpu-media-cdsp.dtso` into the target `YOGA.DTB`, optionally build a desktop image layered with `kas/yoga-83qr-gpu-media.yml`, and confirm clean boot without display or EC regressions.
2. **GPU & GMU probe**: provision `qcom/gen80100_sqe.fw`, verify `dmesg` shows `msm` + `adreno` (`0x44060000`) + `gmu` probe without timeouts, confirm `/dev/dri/renderD*` exists as a `rw` character device (not exercised in unprivileged mocked `tmp` tests), and run `sgl-gpu-check --require-hw` (`HW_ACCEL_READY`).
3. **Freedreno / Turnip & Moonlight**: install the Alpine Vulkan/Mesa/V4L2 packages in `/opt/alpine`, run `vulkaninfo --summary`, `vkcube` / `glxgears`, verify Iris `/dev/video*` (`v4l2-ctl --list-devices`), and test Moonlight hardware decode vs safe `QT_QUICK_BACKEND=software` fallback.
4. **CDSP FastRPC NPU**: provision `qcom/glymur/LENOVO/83QR/qccdsp8480.mbn` and `cdsp_dtbs.elf`, verify `/sys/class/remoteproc/remoteproc*/state` reaches `running`, confirm `/dev/fastrpc-*` and `/dev/dma_heap/*` appear, run `sgl-cdsp-check --require-cdsp` (`CDSP_FASTRPC_READY`), and run an end-to-end FastRPC userspace test.
5. **Thermal & power soak**: verify temperatures, fan/throttling behavior, and battery/PD stability under combined GPU, Iris video, and CDSP load.
