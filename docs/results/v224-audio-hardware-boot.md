# SGL 83QR v2.2.4-audio Real-Silicon Audio & Hexagon NPU Verification

Verified live on physical **Lenovo Yoga Slim 7x Gen 11 (`83QR`, X2E-80-100 Mahua, 12-core, 32 GiB LPDDR5X)** on 2027-01-01.

## What Came Alive on Real Silicon

| Subsystem | Status on Yoga 83QR (`v2.2.4-audio`) |
| --- | --- |
| `remoteproc1` (`adsp`) | **`running`** (auto-booted by `sgl-dsp-boot.service` after LUKS unlock; local OEM-signed firmware, not in Git) |
| `remoteproc2` (`cdsp` Hexagon NPU) | **`running`**, `sgl-cdsp-check` → **`STATUS: CDSP_FASTRPC_READY`** (`/dev/fastrpc-cdsp` live) |
| `swr0` + `swr3` (4× WSA8845 quad speakers) | All 4 slaves **`status=Attached`** (`lpass_tlmm` GPIO 12 & 13 `out high`), zero FIFO/transfer errors |
| ALSA card `0` (`GLYMUR-LENOVO-Yoga-Slim7x`) | 5 PCMs (`MultiMedia1..5`) + `DP0`/`DP1`/`DP2` jacks, **0 deferred devices** |
| PipeWire 1.6.12 + WirePlumber 0.5.19 | Active **`HiFi`** profile: **`Built-in Audio Speakers`**, **`Internal 4-DMIC Microphones`**, **`USB-C DisplayPort 0/1/2 Audio`** |
| Speaker playback test | **PASS** — soft 48 kHz chime played via PipeWire with kernel caps (`Digital <= 81`, `PA <= 6`) and zero kernel errors |
| 4-DMIC capture test | **PASS** — 1.30s live capture via PipeWire (`62,400` frames @ `48 kHz`, live ambient RMS `990.0`, tuned to `0 dB` unity) |

## Four Monolithic-Kernel & Real-Silicon Root Causes Solved

1. **`CONFIG_QRTR_SMD=y` (and `CONFIG_QRTR_TUN=y`) in `kernel/hardware.txt`:**
   - Without `QRTR_SMD`, `*.IPCRTR.*` GLINK channels remained unbound, blocking `qcom_pd_mapper` and `pdr_add_lookup("avs/audio", "msm/adsp/audio_pd")` so `q6apm`/`q6prm`/`lpass_tlmm`/SoundWire stayed deferred.
2. **`CONFIG_RESET_GPIO=y` + `CONFIG_GPIO_SHARED_PROXY=y` in `kernel/hardware.txt`:**
   - The 83QR DTS shares `reset-gpios` (`<&lpass_tlmm 12>` Left, `<&lpass_tlmm 13>` Right) across woofer/tweeter pairs. Linux v7.4 handles shared `reset-gpios` via `reset-gpio` + `gpiolib-shared` (`gpio-shared-proxy`). Because `CONFIG_GPIO_SHARED_PROXY` defaults to `m`, it was unset on our monolithic `CONFIG_MODULES=n` build, holding all 4 WSA8845 amps in hardware reset (`in low`, `UNATTACHED`). Enabling both built-ins deasserted GPIO 12 & 13 (`out high`) and attached all 4 amps immediately.
3. **Open-source AudioReach topology (`host/audio/audioreach/GLYMUR-LENOVO-Yoga-Slim7x.m4`):**
   - Compiled locally with `m4` + `alsatplg` into `/usr/lib/firmware/qcom/glymur/GLYMUR-LENOVO-Yoga-Slim7x-tplg.bin` (`28,624` bytes, SHA-256 `572a66a9…3218`). Note: `VA_CODEC_DMA_TX_0` on Yoga 83QR requires 4-channel capture (`CaptureChannels 4` with `DMIC0..3`); 2-channel capture returns `DSP returned error[1001002] 1`.
4. **Real-silicon UCM2 control names + post-LUKS DSP auto-boot (`host/audio/sgl-dsp-boot.service`):**
   - Fixed `WSA WSA RX0/1 MUX` (space, not underscore), added AudioReach FE-to-BE mixer switches (`WSA_CODEC_DMA_RX_0 Audio Mixer MultiMedia1`, `MultiMedia2 Mixer VA_CODEC_DMA_TX_0`, `DISPLAY_PORT_RX_0..2 Audio Mixer MultiMedia3..5`), added `VA DEC0..3 MUX = VA_DMIC`, and aligned WSA884x protection defaults with upstream `alsa-ucm-conf`.
   - Added `sgl-dsp-boot.service` because built-in `qcom_q6v5_pas` runs before LUKS unlock when `/usr/lib/firmware` is not yet mounted.

## Verified Artifacts (NOT committed to Git)

- `SGL-v2.2.4-audio.EFI`: `41859584` bytes, SHA-256 `f7f731128b51d341cec5ad70914ac101eb1b63542c16d77f9d88967e0d15a802`
- `YOGA.DTB`: `199123` bytes, SHA-256 `802c6b2fa9ba9ad5dfc965f0d456a577e4a59c1f14f454c209d2a283d3b8bc3e`
- `GLYMUR-LENOVO-Yoga-Slim7x-tplg.bin`: `28624` bytes, SHA-256 `572a66a9a89135fd14cf292c8c2fa1d2cfe6fc1634542d5046b4011b92be3218` (compiled from `host/audio/audioreach/GLYMUR-LENOVO-Yoga-Slim7x.m4`)
