# Audio setup (WSA8845 quad speakers, 4-DMIC array, USB-C/DP & volume keys)

Targets the Lenovo Yoga Slim 7x Gen 11 (`83QR`, X2E-80-100 Mahua) sound card (`model = "GLYMUR-LENOVO-Yoga-Slim7x"`).

| File | Installed as |
| --- | --- |
| `ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/Lenovo-Yoga-Slim7x-Gen11.conf` | `/usr/share/alsa/ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/Lenovo-Yoga-Slim7x-Gen11.conf` (644) |
| `ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/HiFi.conf` | `/usr/share/alsa/ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/HiFi.conf` (644) |
| `sgl-volume` | `/usr/local/bin/sgl-volume` (755) |

Create the `conf.d` symlink so `alsa-ucm-conf` matches `GLYMUR-LENOVO-Yoga-Slim7x`:

```sh
sudo install -d -m 0755 /usr/share/alsa/ucm2/conf.d/glymur
sudo ln -sfn ../../Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11/Lenovo-Yoga-Slim7x-Gen11.conf \
    /usr/share/alsa/ucm2/conf.d/glymur/GLYMUR-LENOVO-Yoga-Slim7x.conf
```

## Hardware routing and speaker protection

- **Speakers (`WSA Playback`)**: `swr0` (`lpass_wsamacro`, prefix `WSA`) drives `WooferLeft` + `TweeterLeft`; `swr3` (`lpass_wsa2macro`, prefix `WSA2`) drives `WooferRight` + `TweeterRight`. `HiFi.conf` merges all four `PA Volume` controls into `Speakers Volume` via `LibraryConfig.remap.Config`.
- **Conservative gain defaults**: `BootSequence` and `HiFi.conf` initialize `WSA*_RX* Digital Volume` to `55` (scale `0..124`, `84 = 0 dB`) and `PA Volume` to `1`, with `COMP`, `PBR`, `VISENSE`, and `WSA_COMP*` protection switches enabled. Start muted or at low volume on first hardware test and do not force `PA Volume` or `Digital Volume` upward without active thermal/excursion protection.
- **Microphones (`VA Capture`)**: Routes `VA DMIC0`–`VA DMIC3` through `VA_AIF1_CAP Mixer DEC0..3`, merged into `Mic Capture Volume`.
- **USB-C / DisplayPort audio**: `HDMI1`–`HDMI3` map `DisplayPort0..2 Playback` (`DP0 Jack`–`DP2 Jack`). Verify exact FE PCM device numbers (`hw:${CardId},0..4`) with `aplay -l` and `arecord -l` once the ADSP topology is loaded.

## Related branch components

- **Device Tree overlay**: [yoga-83qr-audio-adsp.dtso](../../hardware/overlays/yoga-83qr-audio-adsp.dtso) adds `no-map` on ADSP reserved memory, wires `vdd-micb-supply = <&vreg_l1b_e0>` on `&lpass_vamacro`, and adds `DisplayPort0..2` DAI links while keeping [glymur-lenovo-yoga-slim7x.dts](../../hardware/glymur-lenovo-yoga-slim7x.dts) unmodified.
- **Local DSP firmware verifier**: [check-dsp-firmware.py](../../scripts/check-dsp-firmware.py) checks local `qcom/glymur/LENOVO/83QR/` firmware headers and SHA-256 digests without committing proprietary binaries to Git.

## XFCE volume and mic-mute keys

Bind the media keys as the desktop user (`yoga`):

```sh
k=/commands/custom/XF86Audio
xfconf-query -c xfce4-keyboard-shortcuts -p ${k}RaiseVolume -n -t string -s "/usr/local/bin/sgl-volume up"
xfconf-query -c xfce4-keyboard-shortcuts -p ${k}LowerVolume -n -t string -s "/usr/local/bin/sgl-volume down"
xfconf-query -c xfce4-keyboard-shortcuts -p ${k}Mute -n -t string -s "/usr/local/bin/sgl-volume mute"
xfconf-query -c xfce4-keyboard-shortcuts -p ${k}MicMute -n -t string -s "/usr/local/bin/sgl-volume mic-mute"
```

`sgl-volume` uses `wpctl` (PipeWire, hard-capped at `1.0` / 100%), `pactl` (PulseAudio, clamped to `100%`), or `amixer` (`alsa-utils`), and syncs `/sys/class/leds/platform::micmute/brightness` if present and writable.

## Verification status

- **Static & syntax checks**: `sgl-volume` checked with `sh -n` / `bash -n`, LF line endings verified, and repository verification (`verify_branch.py` covering DT overlay compilation/`fdtoverlay`/`audit-v12` and `unittest`) run in WSL.
- **Physical Yoga 83QR hardware**: **Not yet tested on physical hardware.** Live ALSA `alsaucm` reload, AudioReach topology PCM numbering, `WSA8845` speaker output, `VA DMIC0-3` capture, DisplayPort audio hotplug, and `platform::micmute` LED writes remain to be verified on a booted 83QR with local ADSP firmware installed.
