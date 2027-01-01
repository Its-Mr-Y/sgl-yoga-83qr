# Internal Audio (WSA8845 Quad Speakers, 4-DMIC, ADSP Overlay & UCM2)

**Verified live on physical Lenovo Yoga Slim 7x Gen 11 (83QR) on `v2.2.4-audio` (see [v224-audio-hardware-boot.md](results/v224-audio-hardware-boot.md)): 4× WSA8845 quad speakers, 4-DMIC capture, USB-C DP0–2 audio sinks, and Hexagon NPU CDSP (`CDSP_FASTRPC_READY`) all operational.**

This document covers the internal and DisplayPort audio integration for the Lenovo Yoga Slim 7x Gen 11 (`83QR`, Snapdragon X2 Elite `X2E-80-100` Mahua, ALSA sound card model `GLYMUR-LENOVO-Yoga-Slim7x`).

## Hardware Audio Topology

From [hardware/glymur-lenovo-yoga-slim7x.dts](../hardware/glymur-lenovo-yoga-slim7x.dts):

- **Left speakers (`swr0` / `lpass_wsamacro`, prefix `WSA`):** `WooferLeft` (`speaker@0,0`) and `TweeterLeft` (`speaker@0,1`), WSA8845 on SoundWire bus 0, reset on `lpass_tlmm` GPIO 12.
- **Right speakers (`swr3` / `lpass_wsa2macro`, prefix `WSA2`):** `WooferRight` (`speaker@0,0`) and `TweeterRight` (`speaker@0,1`), WSA8845 on SoundWire bus 3, reset on `lpass_tlmm` GPIO 13.
- **Internal microphones (`lpass_vamacro`):** 4-DMIC array (`VA DMIC0`–`VA DMIC3`) routed to `VA Capture` (`VA_CODEC_DMA_TX_0`), supplied by `vdd-micb` (`&vreg_l1b_e0`).
- **USB-C / DisplayPort audio:** `mdss_dp0`–`mdss_dp2` (`DISPLAY_PORT_RX_0`–`DISPLAY_PORT_RX_2`), added via the Device Tree overlay (`mdss_dp3` is the internal eDP panel and deletes `#sound-dai-cells`).
- **ADSP / CDSP remoteprocs:** `&remoteproc_adsp` requests `qcom/glymur/LENOVO/83QR/qcadsp8480.mbn` and `adsp_dtbs.elf`; `&remoteproc_cdsp` requests `qccdsp8480.mbn` and `cdsp_dtbs.elf`.

## Branch Components

### 1. Device Tree Overlay (`hardware/overlays/yoga-83qr-audio-adsp.dtso`)

[hardware/glymur-lenovo-yoga-slim7x.dts](../hardware/glymur-lenovo-yoga-slim7x.dts) remains byte-identical to Linux v7.4 (`SHA-256: daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c`). After [scripts/mahua.py](../scripts/mahua.py) adapts the base board to the 12-core X2E-80-100 topology, [hardware/overlays/yoga-83qr-audio-adsp.dtso](../hardware/overlays/yoga-83qr-audio-adsp.dtso) applies via `fdtoverlay` to:

- Keep `no-map` set on `&adsp_rpc_remote_heap_mem`, `&adspslpi_mem`, and `&q6_adsp_dtb_mem`.
- Wire `vdd-micb-supply = <&vreg_l1b_e0>` on `&lpass_vamacro` to match `/sound` `audio-routing`.
- Ensure `status = "okay"` on `&remoteproc_adsp`, `&swr0`, `&swr3`, and `&lpass_vamacro`.
- Add `displayport-0-dai-link`, `displayport-1-dai-link`, and `displayport-2-dai-link` under `/sound`.

Safety invariants audited on the merged Mahua DTB ([scripts/audit-v12.py](../scripts/audit-v12.py)): 2 x 6 CPUs (`cluster0`/`cluster1`), cluster-2 phantom PMICs (`pmcx0102_d_e0`, `pmh0104_i_e0`, `pmh0104_j_e0`) omitted, TLMM reserved GPIO ranges preserved (`<4 4>, <10 2>, <44 4>, <65 1>` including EC reset GPIO 65), and thermal critical trips left untouched (`115000` mC).

### 2. ALSA UCM2 & Speaker Protection (`host/audio/ucm2/`)

UCM2 files for card `GLYMUR-LENOVO-Yoga-Slim7x` live under [host/audio/ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/](../host/audio/ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/Lenovo-Yoga-Slim7x-Gen11.conf):

- [Lenovo-Yoga-Slim7x-Gen11.conf](../host/audio/ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/Lenovo-Yoga-Slim7x-Gen11.conf) (`Syntax 4`): declares `SectionUseCase."HiFi"` and a conservative `BootSequence`.
- [HiFi.conf](../host/audio/ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/HiFi.conf): defines `SectionVerb`, `LibraryConfig.remap.Config` (`Speakers Volume` combining all four WSA8845 `PA Volume` controls; `Mic Capture Volume` combining `VA_DEC0..3 Volume`), `SectionDevice."Speaker"`, `SectionDevice."Mic"`, and `SectionDevice."HDMI1"`–`"HDMI3"`.

Speaker-safety measures enforced in both `BootSequence` and `HiFi.conf`:

- **Attenuated initial digital gain:** `WSA WSA_RX0/1 Digital Volume` and `WSA2 WSA_RX0/1 Digital Volume` initialize to `55` on the `0..124` scale (`84 = 0 dB`, roughly `-29 dB` attenuation).
- **Conservative PA step:** `WooferLeft`, `TweeterLeft`, `WooferRight`, and `TweeterRight` `PA Volume` initialize to `1`.
- **Active protection loops:** `COMP`, `PBR`, `VISENSE`, `BOOST`, and `WSA*_COMP1/2` switches are enabled before speaker `DAC` stages turn on.
- **Silent until enabled:** `BootSequence` and `DisableSequence` keep speaker `DAC` and `WSA*_SPK*` switches at `0` and MUX controls at `ZERO`.

### 3. Yocto / kas Profile & UCM2 Recipe

- [meta-sgl-lenovo-glymur/recipes-multimedia/alsa/yoga-83qr-ucm2_1.0.bb](../meta-sgl-lenovo-glymur/recipes-multimedia/alsa/yoga-83qr-ucm2_1.0.bb) installs `Lenovo-Yoga-Slim7x-Gen11.conf` and `HiFi.conf` into `/usr/share/alsa/ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/` and creates `/usr/share/alsa/ucm2/conf.d/glymur/GLYMUR-LENOVO-Yoga-Slim7x.conf`.
- [kas/yoga-83qr-audio.yml](../kas/yoga-83qr-audio.yml) includes [kas/yoga-83qr-wifi.yml](../kas/yoga-83qr-wifi.yml), appends `alsa pulseaudio` to `DISTRO_FEATURES`, and explicitly installs `yoga-83qr-ucm2`, `alsa-ucm-conf`, `alsa-utils-*`, and `pulseaudio-*` (required because `sgl-yoga-disk.bb` sets `NO_RECOMMENDATIONS = "1"`).
- Kernel configuration notes: [kernel/hardware.txt](../kernel/hardware.txt) already enables `SND_SOC_QCOM`, `SND_SOC_X1E80100`, `SND_SOC_WSA884X`, `SND_SOC_LPASS_WSA_MACRO`, `SND_SOC_LPASS_VA_MACRO`, `SOUNDWIRE`, `SOUNDWIRE_QCOM`, `QCOM_APR`, `PINCTRL_LPASS_LPI`, `PINCTRL_SM8650_LPASS_LPI`, `REMOTEPROC`, `QCOM_Q6V5_PAS`, and `SND_USB_AUDIO`. External kernel builds must also carry any required DisplayPort/HDMI codec config and matching AudioReach topology files.

### 4. Local DSP Firmware Verification (`scripts/check-dsp-firmware.py`)

Per [PORT.md](PORT.md), **zero proprietary firmware binaries are stored in Git** (`.mbn`, `.elf`, `.fw`, `.bin`, `.tlv`, `.dtb`, `.dtbo` are excluded). [scripts/check-dsp-firmware.py](../scripts/check-dsp-firmware.py) is strictly offline and read-only toward source files:

- Verifies `qcadsp8480.mbn`, `adsp_dtbs.elf`, `qccdsp8480.mbn`, and `cdsp_dtbs.elf` (or ADSP-only via `--adsp-only`) in a user-supplied directory outside Git.
- Validates ELF32/ELF64 little-endian headers, program header bounds, `PT_NULL`/`PT_LOAD` presence, and `0xd00dfeed` FDT magic inside `PT_LOAD` segments for `*_dtbs.elf`.
- Rejects symlinks, X1 Elite (`83ED` / `qcadsp8380.mbn` / `qccdsp8380.mbn` / `x1e80100`) firmware markers, and target or plan output paths inside the Git repository.
- Computes SHA-256 digests, checks optional `--expected-sha256` JSON manifests, and prints manual `sudo install` and `sha256sum -c -` commands without copying or flashing anything automatically.
- Linux runtime compatibility and vendor redistribution rights remain unverified; extract and verify locally from the device's own Windows DriverStore package before testing.

Example offline check:

```sh
python3 scripts/check-dsp-firmware.py /path/to/local-83qr-fw --recursive
```

### 5. XFCE Volume & Mic-Mute Handler (`host/audio/sgl-volume`)

[host/audio/sgl-volume](../host/audio/sgl-volume) (see [host/audio/README.md](../host/audio/README.md)) handles `up`, `down`, `mute`, and `mic-mute` (`micmute`):

- Tries `wpctl` (PipeWire, capped with `-l 1.0` at 100%), then `pactl` (PulseAudio, clamped to `100%`), then `amixer` (`Master`/`Speakers`/`PCM` and `Capture`/`Mic`).
- Updates `/sys/class/leds/platform::micmute/brightness` if that sysfs LED node exists and is writable.
- Note: `sgl-volume` is staged under `host/audio/` for manual installation to `/usr/local/bin/sgl-volume` (`0755`) and XFCE shortcut binding via `xfconf-query` (it is not automatically installed by `yoga-83qr-ucm2_1.0.bb`).

## Verification Status

### Verified Offline (WSL / Synthetic)

| Check | Scope & Outcome |
| --- | --- |
| Reference board DTS integrity | `hardware/glymur-lenovo-yoga-slim7x.dts` SHA-256 unchanged (`daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c`). |
| DT overlay compile & merge | `cpp-13` + `dtc -@` + `fdtoverlay` of `yoga-83qr-audio-adsp.dtso` onto Mahua-adapted v7.4 base DTB passes; `audit-v12.py` confirms 12 CPUs, cluster-2 PMIC exclusions, GPIO 65 reservation, and 34 shared-address pairs with no dual enable. |
| UCM2 structure & safety | [tests/test_audio_ucm.py](../tests/test_audio_ucm.py) verifies LF endings, `Syntax 4`, balanced `{}`/`[]`, required `SectionUseCase`/`SectionVerb`/`SectionDevice` (`Speaker`, `Mic`, `HDMI1`–`HDMI3`), `Speakers Volume`/`Mic Capture Volume` remaps, digital gain (`<= 65`) and PA gain (`<= 2`) caps, and protection switches. |
| DSP firmware verifier | `tests/test_audio_ucm.py` tests `check-dsp-firmware.py` against synthetic ELF32/ELF64 and FDT payloads, `--expected-sha256`, `--adsp-only`, and rejection of bad magic, big-endian ELF, truncated headers, `83ED`/`8380` markers, symlinks, and repo-internal paths. |
| `sgl-volume` shell checks | `sh -n` and `bash -n` syntax checks pass; stubbed `wpctl` and `pactl` tests verify 5% stepping, 100% cap, mute/mic-mute, and exit code `2` on invalid arguments. |

### Not Yet Verified on Physical Yoga 83QR Hardware

The following require an external kernel build, a full Yocto/kas build (not run here), local ADSP firmware + AudioReach topology files, and a physical 83QR boot:

- Full `kas build kas/yoga-83qr-audio.yml` BitBake image build.
- `&remoteproc_adsp` booting `qcadsp8480.mbn` + `adsp_dtbs.elf` cleanly without IOMMU faults or memory overlaps.
- AudioReach topology loading, actual FE PCM device numbering (`hw:${CardId},0..4`), and `DP0..2 Jack` control names.
- `alsaucm -c GLYMUR-LENOVO-Yoga-Slim7x` reload, `WSA8845` quad-speaker playback without distortion/over-excursion, `VA DMIC0..3` 4-channel capture, USB-C/DisplayPort audio hotplug, and `platform::micmute` sysfs LED writes.

## On-Device Check Checklist (Future Hardware Trial)

Before any first playback test on a booted Yoga 83QR with local ADSP firmware installed:

1. Start muted or at low volume (`<= 20%`). Do not raise `WSA*_RX* Digital Volume` above `84` (`0 dB`) or `PA Volume` without confirmed active `COMP`/`PBR`/`VISENSE` speaker protection.
2. Inspect kernel bring-up: `dmesg | grep -iE 'adsp|remoteproc|soundwire|wsa884|glymur|snd|lpass'`.
3. Verify card, PCM indices, and controls: `aplay -l`, `arecord -l`, and `amixer -c GLYMUR-LENOVO-Yoga-Slim7x scontrols`.
4. Test UCM2 activation and low-volume playback: `alsaucm -c GLYMUR-LENOVO-Yoga-Slim7x set _verb HiFi set _enadev Speaker` followed by `speaker-test -c 2 -t wav -l 1`.
