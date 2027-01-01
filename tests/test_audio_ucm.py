"""Offline tests for 83QR WSA8845 audio UCM2, DSP firmware verifier, sgl-volume, and audio DT overlay."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
UCM2_DIR = REPO_ROOT / "host/audio/ucm2/Qualcomm/glymur/Lenovo-Yoga-Slim7x-Gen11"
CARD_CONF = UCM2_DIR / "Lenovo-Yoga-Slim7x-Gen11.conf"
HIFI_CONF = UCM2_DIR / "HiFi.conf"
SGL_VOLUME = REPO_ROOT / "host/audio/sgl-volume"
AUDIO_DTSO = REPO_ROOT / "hardware/overlays/yoga-83qr-audio-adsp.dtso"
BOARD_DTS = REPO_ROOT / "hardware/glymur-lenovo-yoga-slim7x.dts"
BASE_BOARD_SHA = "daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c"
UCM2_RECIPE = REPO_ROOT / "meta-sgl-lenovo-glymur/recipes-multimedia/alsa/yoga-83qr-ucm2_1.0.bb"

dsp_fw = runpy.run_path(str(REPO_ROOT / "scripts/check-dsp-firmware.py"))

SPEAKERS = ("WooferLeft", "TweeterLeft", "WooferRight", "TweeterRight")
DIGITAL_VOL_CTLS = (
    "WSA WSA_RX0 Digital Volume",
    "WSA WSA_RX1 Digital Volume",
    "WSA2 WSA_RX0 Digital Volume",
    "WSA2 WSA_RX1 Digital Volume",
)
# Scale 0..124 where 84 = 0 dB; keep initial boot/enable defaults conservatively attenuated.
MAX_SAFE_DIGITAL_VOL = 75
MAX_SAFE_PA_VOL = 6


def strip_ucm_comments_and_strings(text: str) -> str:
    """Return text with UCM2 # comments and double-quoted strings stripped for delimiter checks."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_quote = False
    while i < n:
        ch = text[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_quote = False
            i += 1
            continue
        if ch == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == '"':
            in_quote = True
            i += 1
            continue
        out.append(ch)
        i += 1
    if in_quote:
        raise AssertionError("Unterminated double-quoted string in UCM2 file")
    return "".join(out)


def check_balanced_delimiters(text: str) -> None:
    """Verify balanced {} and [] pairs outside comments and quoted strings."""
    cleaned = strip_ucm_comments_and_strings(text)
    pairs = {"{": "}", "[": "]"}
    closing = {v: k for k, v in pairs.items()}
    stack: list[str] = []
    for idx, ch in enumerate(cleaned):
        if ch in pairs:
            stack.append(ch)
        elif ch in closing:
            if not stack or stack[-1] != closing[ch]:
                raise AssertionError(f"Unmatched {ch!r} at cleaned offset {idx}")
            stack.pop()
    if stack:
        raise AssertionError(f"Unclosed UCM2 delimiters: {stack}")


def extract_ucm_block(text: str, header_pattern: str) -> str:
    """Extract the brace- or bracket-delimited block following header_pattern."""
    m = re.search(header_pattern, text)
    if not m:
        raise AssertionError(f"Missing UCM2 section matching {header_pattern!r}")
    start = m.end() - 1
    open_ch = text[start]
    close_ch = "}" if open_ch == "{" else "]"
    depth = 0
    in_quote = False
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_quote = False
        else:
            if ch == "#":
                while i < n and text[i] != "\n":
                    i += 1
                continue
            if ch == '"':
                in_quote = True
            elif ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
                if depth == 0:
                    return text[start : i + 1]
        i += 1
    raise AssertionError(f"Unterminated block for {header_pattern!r}")


def parse_csets(block: str) -> dict[str, list[str]]:
    """Parse UCM2 `cset "name='<ctl>' <val>"` entries in order."""
    controls: dict[str, list[str]] = {}
    for name, val in re.findall(r"""cset\s+"name='([^']+)'\s+([^"]+)"\s*""", block):
        controls.setdefault(name, []).append(val.strip())
    return controls


def build_synthetic_elf(
    *,
    elf_class: int = 1,
    ei_data: int = 1,
    e_machine: int = 164,
    phdrs: list[tuple[int, bytes]] | None = None,
    magic: bytes = b"\x7fELF",
) -> bytes:
    """Construct a minimal synthetic ELF32/ELF64 MBN-like payload for offline testing."""
    if phdrs is None:
        phdrs = [(0, b""), (1, b"\x00" * 16)]

    ehsize = 52 if elf_class == 1 else 64
    phentsize = 32 if elf_class == 1 else 56
    phoff = ehsize
    phnum = len(phdrs)
    data_offset = phoff + phnum * phentsize

    segments: list[bytes] = []
    ph_table = bytearray()
    cur = data_offset
    for p_type, payload in phdrs:
        p_offset = cur if payload else 0
        p_filesz = len(payload)
        p_memsz = max(p_filesz, 16 if p_type == 1 else 0)
        if elf_class == 1:
            ph_table += struct.pack("<8I", p_type, p_offset, 0x80000000, 0x80000000, p_filesz, p_memsz, 5, 0x1000)
        else:
            ph_table += struct.pack("<2I6Q", p_type, 5, p_offset, 0x80000000, 0x80000000, p_filesz, p_memsz, 0x1000)
        if payload:
            segments.append(payload)
            cur += p_filesz

    ident = magic + bytes([elf_class, ei_data, 1]) + b"\x00" * 9
    if elf_class == 1:
        hdr = struct.pack(
            "<16sHHIIIIIHHHHHH",
            ident, 2, e_machine, 1, 0x80000000, phoff, 0, 0, ehsize, phentsize, phnum, 0, 0, 0,
        )
    else:
        hdr = struct.pack(
            "<16sHHIQQQIHHHHHH",
            ident, 2, e_machine, 1, 0x80000000, phoff, 0, 0, ehsize, phentsize, phnum, 0, 0, 0,
        )
    return hdr + bytes(ph_table) + b"".join(segments)


def find_dt_toolchain() -> tuple[str | None, str | None, str | None, Path | None]:
    """Locate cpp-13, dtc, fdtoverlay, and upstream-ref v7.4 if available."""
    tools_root = Path.home() / "sgl-swarm/tools/root"
    extra_bins = [str(tools_root / "usr/bin"), str(tools_root / "bin")]
    search_path = os.pathsep.join(extra_bins + [os.environ.get("PATH", "")])

    cpp = shutil.which("cpp-13", path=search_path) or shutil.which("cpp", path=search_path)
    dtc = shutil.which("dtc", path=search_path)
    fdtoverlay = shutil.which("fdtoverlay", path=search_path)

    ref_candidates = [
        REPO_ROOT.parent.parent / "upstream-ref/v7.4",
        Path.home() / "sgl-swarm/upstream-ref/v7.4",
    ]
    upstream_v74 = next((p for p in ref_candidates if (p / "arch/arm64/boot/dts/qcom/glymur.dtsi").exists()), None)
    return cpp, dtc, fdtoverlay, upstream_v74


class TestAudioUcm2(unittest.TestCase):
    def test_ucm2_files_lf_and_balanced_delimiters(self):
        for path in (CARD_CONF, HIFI_CONF):
            raw = path.read_bytes()
            self.assertNotIn(b"\r\n", raw, f"{path.name} must use LF line endings")
            text = raw.decode("utf-8")
            self.assertIsNotNone(re.search(r"^Syntax\s+4\b", text, re.MULTILINE), f"{path.name} must declare UCM2 Syntax 4")
            check_balanced_delimiters(text)

    def test_card_conf_usecase_and_boot_sequence_safety(self):
        text = CARD_CONF.read_text(encoding="utf-8")
        usecase = extract_ucm_block(text, r'SectionUseCase\."HiFi"\s*\{')
        self.assertIn('File "HiFi.conf"', usecase)

        boot = extract_ucm_block(text, r"BootSequence\s*\[")
        csets = parse_csets(boot)

        for ctl in DIGITAL_VOL_CTLS:
            self.assertIn(ctl, csets, f"BootSequence missing {ctl}")
            val = int(csets[ctl][-1])
            self.assertGreaterEqual(val, 0)
            self.assertLessEqual(val, MAX_SAFE_DIGITAL_VOL, f"{ctl} too high at boot: {val}")

        for spk in SPEAKERS:
            pa = f"{spk} PA Volume"
            self.assertIn(pa, csets, f"BootSequence missing {pa}")
            pa_val = int(csets[pa][-1])
            self.assertGreaterEqual(pa_val, 0)
            self.assertLessEqual(pa_val, MAX_SAFE_PA_VOL, f"{pa} too high at boot: {pa_val}")

            for prot in ("COMP", "PBR", "BOOST"):
                self.assertEqual(csets[f"{spk} {prot} Switch"][-1], "1", f"BootSequence must enable {spk} {prot}")
            self.assertEqual(csets[f"{spk} VISENSE Switch"][-1], "0")
            self.assertEqual(csets[f"{spk} DAC Switch"][-1], "0", f"BootSequence must keep {spk} DAC off")

        for prefix in ("WSA", "WSA2"):
            for i in (1, 2):
                self.assertEqual(csets[f"{prefix} WSA_COMP{i} Switch"][-1], "0")

        for idx in range(4):
            self.assertEqual(csets[f"VA_DEC{idx} Volume"][-1], "84")

    def test_hifi_sections_remaps_and_speaker_safety(self):
        text = HIFI_CONF.read_text(encoding="utf-8")
        verb = extract_ucm_block(text, r"SectionVerb\s*\{")
        verb_enable = parse_csets(extract_ucm_block(verb, r"EnableSequence\s*\["))
        verb_disable = parse_csets(extract_ucm_block(verb, r"DisableSequence\s*\["))

        for ctl in DIGITAL_VOL_CTLS:
            self.assertLessEqual(int(verb_enable[ctl][-1]), MAX_SAFE_DIGITAL_VOL)
        for spk in SPEAKERS:
            self.assertLessEqual(int(verb_enable[f"{spk} PA Volume"][-1]), MAX_SAFE_PA_VOL)
            self.assertEqual(verb_disable[f"{spk} DAC Switch"][-1], "0")
        self.assertEqual(verb_enable["WSA_CODEC_DMA_RX_0 Audio Mixer MultiMedia1"][-1], "1")
        self.assertEqual(verb_enable["MultiMedia2 Mixer VA_CODEC_DMA_TX_0"][-1], "1")
        for idx, mm in ((0, 3), (1, 4), (2, 5)):
            self.assertEqual(verb_enable[f"DISPLAY_PORT_RX_{idx} Audio Mixer MultiMedia{mm}"][-1], "1")

        remap = extract_ucm_block(text, r"LibraryConfig\.remap\.Config\s*\{")
        self.assertIn("\"name='Speakers Volume'\"", remap)
        self.assertIn("\"name='Mic Capture Volume'\"", remap)
        for spk in SPEAKERS:
            self.assertIn(f"\"name='{spk} PA Volume'\"", remap)
        for idx in range(4):
            self.assertIn(f"\"name='VA_DEC{idx} Volume'\"", remap)

        speaker = extract_ucm_block(text, r'SectionDevice\."Speaker"\s*\{')
        spk_en = parse_csets(extract_ucm_block(speaker, r"EnableSequence\s*\["))
        spk_dis = parse_csets(extract_ucm_block(speaker, r"DisableSequence\s*\["))
        for spk in SPEAKERS:
            for sw in ("COMP", "PBR", "BOOST", "DAC"):
                self.assertEqual(spk_en[f"{spk} {sw} Switch"][-1], "1")
            self.assertEqual(spk_en[f"{spk} VISENSE Switch"][-1], "0")
        for prefix in ("WSA", "WSA2"):
            for ch in (0, 1):
                self.assertEqual(spk_en[f"{prefix} WSA RX{ch} MUX"][-1], "AIF1_PB")
                self.assertEqual(spk_dis[f"{prefix} WSA RX{ch} MUX"][-1], "ZERO")
            self.assertEqual(spk_dis[f"{spk} DAC Switch"][-1], "0")
            self.assertEqual(spk_dis[f"{spk} BOOST Switch"][-1], "0")
        self.assertIn('PlaybackPCM "hw:${CardId},0"', speaker)
        self.assertIn('PlaybackMixerElem "Speakers"', speaker)

        mic = extract_ucm_block(text, r'SectionDevice\."Mic"\s*\{')
        mic_en = parse_csets(extract_ucm_block(mic, r"EnableSequence\s*\["))
        mic_dis = parse_csets(extract_ucm_block(mic, r"DisableSequence\s*\["))
        for idx in range(4):
            self.assertEqual(mic_en[f"VA DEC{idx} MUX"][-1], "VA_DMIC")
            self.assertEqual(mic_en[f"VA DMIC MUX{idx}"][-1], f"DMIC{idx}")
            self.assertEqual(mic_en[f"VA_AIF1_CAP Mixer DEC{idx}"][-1], "1")
            self.assertEqual(mic_dis[f"VA_AIF1_CAP Mixer DEC{idx}"][-1], "0")
            self.assertEqual(mic_dis[f"VA DMIC MUX{idx}"][-1], "ZERO")
        self.assertIn('CapturePCM "hw:${CardId},1"', mic)
        self.assertIn("CaptureChannels 4", mic)

        for idx, pcm in ((1, 2), (2, 3), (3, 4)):
            hdmi = extract_ucm_block(text, rf'SectionDevice\."HDMI{idx}"\s*\{{')
            self.assertIn(f'PlaybackPCM "hw:${{CardId}},{pcm}"', hdmi)
            self.assertIn(f'JackControl "DP{idx - 1} Jack"', hdmi)


    def test_audioreach_topology_m4_and_dsp_boot_service(self):
        m4_path = REPO_ROOT / "host/audio/audioreach/GLYMUR-LENOVO-Yoga-Slim7x.m4"
        raw = m4_path.read_bytes()
        self.assertNotIn(b"\r\n", raw)
        m4 = raw.decode("utf-8")
        for token in (
            "FRONTEND_DAI_MULTIMEDIA1",
            "FRONTEND_DAI_MULTIMEDIA2",
            "FRONTEND_DAI_MULTIMEDIA3",
            "FRONTEND_DAI_MULTIMEDIA4",
            "FRONTEND_DAI_MULTIMEDIA5",
            "WSA_CODEC_DMA_RX_0",
            "VA_CODEC_DMA_TX_0",
            "DISPLAY_PORT_RX_0",
            "DISPLAY_PORT_RX_1",
            "DISPLAY_PORT_RX_2",
        ):
            self.assertIn(token, m4)

        dsp_boot = REPO_ROOT / "host/audio/sgl-dsp-boot"
        self.assertTrue(os.access(dsp_boot, os.X_OK), "sgl-dsp-boot must be executable")
        res = subprocess.run(["sh", "-n", str(dsp_boot)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

        unit = (REPO_ROOT / "host/audio/sgl-dsp-boot.service").read_text(encoding="utf-8")
        self.assertIn("ExecStart=/usr/local/sbin/sgl-dsp-boot", unit)
        self.assertIn("After=local-fs.target", unit)

        hw_txt = (REPO_ROOT / "kernel/hardware.txt").read_text(encoding="utf-8")
        for sym in ("QRTR_SMD", "QRTR_TUN", "RESET_GPIO", "GPIO_SHARED_PROXY"):
            self.assertIn(sym, hw_txt.splitlines())

    def test_ucm2_recipe_matches_card_model_and_files(self):
        recipe = UCM2_RECIPE.read_text(encoding="utf-8")
        dts = BOARD_DTS.read_text(encoding="utf-8")
        self.assertIn('model = "GLYMUR-LENOVO-Yoga-Slim7x";', dts)
        self.assertIn("Lenovo-Yoga-Slim7x-Gen11.conf", recipe)
        self.assertIn("HiFi.conf", recipe)
        self.assertIn("GLYMUR-LENOVO-Yoga-Slim7x.conf", recipe)


class TestCheckDspFirmware(unittest.TestCase):
    def _write_synthetic_set(self, root: Path, nested: bool = False) -> dict[str, bytes]:
        base = root / "qcom/glymur/LENOVO/83QR" if nested else root
        base.mkdir(parents=True, exist_ok=True)
        fdt_blob = struct.pack(">II", 0xD00DFEED, 40) + b"\x00" * 32
        files = {
            "qcadsp8480.mbn": build_synthetic_elf(elf_class=1, e_machine=164),
            "adsp_dtbs.elf": build_synthetic_elf(elf_class=1, e_machine=164, phdrs=[(0, b""), (1, fdt_blob)]),
            "qccdsp8480.mbn": build_synthetic_elf(elf_class=2, e_machine=164),
            "cdsp_dtbs.elf": build_synthetic_elf(elf_class=2, e_machine=164, phdrs=[(1, fdt_blob)]),
        }
        for name, data in files.items():
            (base / name).write_bytes(data)
        return files

    def test_valid_synthetic_elf_mbn_and_expected_sha256(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "extracted"
            target_root = tmp_path / "staging-firmware"
            files = self._write_synthetic_set(src, nested=True)

            expected = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
            manifest = tmp_path / "expected.json"
            manifest.write_text(json.dumps(expected), encoding="utf-8")
            plan_out = tmp_path / "plan.json"

            with contextlib.redirect_stdout(io.StringIO()):
                rc = dsp_fw["main"](
                    [
                        str(src),
                        "--target-root",
                        str(target_root),
                        "--expected-sha256",
                        str(manifest),
                        "--plan-out",
                        str(plan_out),
                        "--json",
                    ]
                )
            self.assertEqual(rc, 0)
            plan = json.loads(plan_out.read_text(encoding="utf-8"))
            self.assertFalse(plan["auto_installed"])
            self.assertEqual(plan["mode"], "offline-local-plan")
            self.assertEqual(len(plan["files"]), 4)
            by_name = {f["name"]: f for f in plan["files"]}
            for name, data in files.items():
                self.assertEqual(by_name[name]["sha256"], expected[name])
                self.assertEqual(by_name[name]["size_bytes"], len(data))
            self.assertFalse(by_name["qcadsp8480.mbn"]["elf"]["contains_fdt"])
            self.assertTrue(by_name["adsp_dtbs.elf"]["elf"]["contains_fdt"])
            self.assertTrue(by_name["cdsp_dtbs.elf"]["elf"]["contains_fdt"])
            self.assertFalse((target_root / "qcom").exists(), "verifier must never copy files")

    def test_adsp_only_and_sha_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "adsp-only"
            src.mkdir()
            adsp = build_synthetic_elf(elf_class=1)
            dtbs = build_synthetic_elf(elf_class=1, phdrs=[(1, struct.pack(">II", 0xD00DFEED, 16) + b"\x00" * 8)])
            (src / "qcadsp8480.mbn").write_bytes(adsp)
            (src / "adsp_dtbs.elf").write_bytes(dtbs)

            plan = dsp_fw["build_install_plan"](src, target_root=Path(tmp) / "out", adsp_only=True)
            self.assertEqual([f["name"] for f in plan["files"]], ["qcadsp8480.mbn", "adsp_dtbs.elf"])

            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                dsp_fw["build_install_plan"](
                    src,
                    target_root=Path(tmp) / "out",
                    expected_sha256={"qcadsp8480.mbn": "0" * 64},
                    adsp_only=True,
                )

            with self.assertRaisesRegex(ValueError, "missing entry"):
                dsp_fw["build_install_plan"](
                    src,
                    target_root=Path(tmp) / "out",
                    expected_sha256={},
                    adsp_only=True,
                )

            with self.assertRaisesRegex(ValueError, "missing entry"):
                dsp_fw["build_install_plan"](
                    src,
                    target_root=Path(tmp) / "out",
                    expected_sha256={"qcadsp8480.mbn": hashlib.sha256(adsp).hexdigest()},
                    adsp_only=True,
                )

            with self.assertRaisesRegex(ValueError, "unknown firmware key"):
                dsp_fw["build_install_plan"](
                    src,
                    target_root=Path(tmp) / "out",
                    expected_sha256={"qcadsp8480.typo": hashlib.sha256(adsp).hexdigest()},
                    adsp_only=True,
                )

    def test_rejects_bad_elf_cross_model_symlinks_and_repo_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out_root = tmp_path / "out"

            # 1. Invalid ELF magic
            bad_magic = tmp_path / "bad-magic"
            self._write_synthetic_set(bad_magic)
            (bad_magic / "qcadsp8480.mbn").write_bytes(b"NOPE" + b"\x00" * 64)
            with self.assertRaisesRegex(ValueError, "missing ELF/MBN magic"):
                dsp_fw["build_install_plan"](bad_magic, target_root=out_root)

            # 2. Big-endian ELF rejected
            bad_endian = tmp_path / "bad-endian"
            self._write_synthetic_set(bad_endian)
            (bad_endian / "adsp_dtbs.elf").write_bytes(build_synthetic_elf(ei_data=2))
            with self.assertRaisesRegex(ValueError, "little-endian"):
                dsp_fw["build_install_plan"](bad_endian, target_root=out_root)

            # 3. Truncated program headers rejected
            trunc = tmp_path / "truncated"
            self._write_synthetic_set(trunc)
            valid = (trunc / "qccdsp8480.mbn").read_bytes()
            (trunc / "qccdsp8480.mbn").write_bytes(valid[:64])
            with self.assertRaisesRegex(ValueError, "truncated program header"):
                dsp_fw["build_install_plan"](trunc, target_root=out_root)

            # 3b. ELF with no program headers or truncated PT_LOAD segment rejected
            no_ph = tmp_path / "no-phdrs"
            self._write_synthetic_set(no_ph)
            (no_ph / "qcadsp8480.mbn").write_bytes(build_synthetic_elf(phdrs=[]))
            with self.assertRaisesRegex(ValueError, "no program headers"):
                dsp_fw["build_install_plan"](no_ph, target_root=out_root)

            trunc_load = tmp_path / "trunc-load"
            self._write_synthetic_set(trunc_load)
            payload_elf = build_synthetic_elf(phdrs=[(1, b"\x00" * 64)])
            (trunc_load / "qcadsp8480.mbn").write_bytes(payload_elf[:-8])
            with self.assertRaisesRegex(ValueError, "truncated PT_LOAD"):
                dsp_fw["build_install_plan"](trunc_load, target_root=out_root)

            # 4. Cross-model 83ED / 8380 markers rejected
            cross = tmp_path / "cross-model"
            self._write_synthetic_set(cross)
            (cross / "qcadsp8380.mbn").write_bytes(build_synthetic_elf())
            with self.assertRaisesRegex(ValueError, "83ED / 8380"):
                dsp_fw["build_install_plan"](cross, target_root=out_root)

            # 5. Symlink firmware file rejected
            sym = tmp_path / "symlinked"
            self._write_synthetic_set(sym)
            real = sym / "real.mbn"
            (sym / "qcadsp8480.mbn").replace(real)
            (sym / "qcadsp8480.mbn").symlink_to(real)
            with self.assertRaisesRegex(ValueError, "symlink"):
                dsp_fw["build_install_plan"](sym, target_root=out_root)

            # 6. Target root inside Git repo rejected
            good = tmp_path / "good"
            self._write_synthetic_set(good)
            with self.assertRaisesRegex(ValueError, "outside the Git repository"):
                dsp_fw["build_install_plan"](good, target_root=REPO_ROOT / "firmware")


class TestSglVolume(unittest.TestCase):
    def test_shell_syntax_and_cap_guards(self):
        raw = SGL_VOLUME.read_bytes()
        self.assertNotIn(b"\r\n", raw, "sgl-volume must use LF line endings")
        text = raw.decode("utf-8")
        self.assertTrue(text.startswith("#!/bin/sh\n"))
        self.assertIn("wpctl set-volume -l 1.0 @DEFAULT_AUDIO_SINK@", text)
        self.assertIn('[ "$next" -gt 100 ] && next=100', text)

        for shell in ("sh", "bash"):
            exe = shutil.which(shell)
            if exe:
                r = subprocess.run([exe, "-n", str(SGL_VOLUME)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{shell} -n failed: {r.stderr}")

    def test_stubbed_wpctl_and_pactl_behavior(self):
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            log = Path(tmp) / "calls.log"

            wpctl = bindir / "wpctl"
            wpctl.write_text(
                "#!/bin/sh\n"
                f'printf "%s\\n" "$*" >> "{log}"\n'
                'if [ "$1" = "get-volume" ]; then echo "Volume: 0.45 [MUTED]"; fi\n',
                encoding="utf-8",
            )
            wpctl.chmod(0o755)

            env = {"PATH": f"{bindir}:/bin:/usr/bin"}
            for arg in ("up", "down", "mute", "mic-mute"):
                r = subprocess.run(["sh", str(SGL_VOLUME), arg], env=env, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)

            bad = subprocess.run(["sh", str(SGL_VOLUME), "bogus"], env=env, capture_output=True, text=True)
            self.assertEqual(bad.returncode, 2)

            calls = log.read_text(encoding="utf-8").splitlines()
            self.assertIn("set-volume -l 1.0 @DEFAULT_AUDIO_SINK@ 5%+", calls)
            self.assertIn("set-volume @DEFAULT_AUDIO_SINK@ 5%-", calls)
            self.assertIn("set-mute @DEFAULT_AUDIO_SINK@ toggle", calls)
            self.assertIn("set-mute @DEFAULT_AUDIO_SOURCE@ toggle", calls)

            # Remove wpctl and test pactl 100% cap when sink is already at 98%
            wpctl.unlink()
            log.write_text("", encoding="utf-8")
            pactl = bindir / "pactl"
            pactl.write_text(
                "#!/bin/sh\n"
                f'printf "%s\\n" "$*" >> "{log}"\n'
                'if [ "$1" = "get-sink-volume" ]; then\n'
                '  echo "Volume: front-left: 64225 /  98% / -0.52 dB,   front-right: 64225 /  98% / -0.52 dB"\n'
                "fi\n",
                encoding="utf-8",
            )
            pactl.chmod(0o755)

            r = subprocess.run(["sh", str(SGL_VOLUME), "up"], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("set-sink-volume @DEFAULT_SINK@ 100%", log.read_text(encoding="utf-8").splitlines())

            # pactl get-sink-volume failure must not reset sink volume to 5%
            log.write_text("", encoding="utf-8")
            pactl.write_text(
                "#!/bin/sh\n"
                f'printf "%s\\n" "$*" >> "{log}"\n'
                'if [ "$1" = "get-sink-volume" ]; then exit 1; fi\n',
                encoding="utf-8",
            )
            pactl.chmod(0o755)
            r_fail = subprocess.run(["sh", str(SGL_VOLUME), "up"], env=env, capture_output=True, text=True)
            self.assertNotEqual(r_fail.returncode, 0)
            self.assertEqual(log.read_text(encoding="utf-8").splitlines(), ["get-sink-volume @DEFAULT_SINK@"])


class TestAudioAdspOverlay(unittest.TestCase):
    def test_reference_dts_unmodified_and_overlay_header(self):
        self.assertEqual(hashlib.sha256(BOARD_DTS.read_bytes()).hexdigest(), BASE_BOARD_SHA)
        raw = AUDIO_DTSO.read_bytes()
        self.assertNotIn(b"\r\n", raw, "yoga-83qr-audio-adsp.dtso must use LF line endings")
        text = raw.decode("utf-8")
        self.assertIn("/dts-v1/;", text)
        self.assertIn("/plugin/;", text)

    def test_dtc_and_fdtoverlay_on_mahua_board(self):
        cpp, dtc, fdtoverlay, upstream_v74 = find_dt_toolchain()
        if not (cpp and dtc and fdtoverlay and upstream_v74):
            self.skipTest("Requires cpp-13/cpp, dtc, fdtoverlay, and upstream-ref/v7.4")

        mahua = runpy.run_path(str(REPO_ROOT / "scripts/mahua.py"))
        audit12 = runpy.run_path(str(REPO_ROOT / "scripts/audit-v12.py"))
        qcom = upstream_v74 / "arch/arm64/boot/dts/qcom"
        inc = upstream_v74 / "include"

        env = os.environ.copy()
        tools_root = Path.home() / "sgl-swarm/tools/root"
        if tools_root.exists():
            env["LD_LIBRARY_PATH"] = f"{tools_root}/usr/lib/x86_64-linux-gnu:{tools_root}/usr/lib:" + env.get(
                "LD_LIBRARY_PATH", ""
            )

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            base_dts = tdir / "mahua-yoga.dts"
            base_pp = tdir / "mahua-yoga.pp"
            base_dtb = tdir / "mahua-yoga.dtb"
            ov_pp = tdir / "audio-adsp.pp"
            ov_dtbo = tdir / "audio-adsp.dtbo"
            merged_dtb = tdir / "merged.dtb"

            base_dts.write_text(mahua["adapt"](BOARD_DTS.read_text(encoding="utf-8")), encoding="utf-8")

            subprocess.run(
                [
                    cpp, "-nostdinc", "-I", str(BOARD_DTS.parent), "-I", str(qcom), "-I", str(inc),
                    "-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(base_dts), "-o", str(base_pp),
                ],
                env=env, check=True, capture_output=True, text=True,
            )
            subprocess.run(
                [dtc, "-I", "dts", "-O", "dtb", "-@", "-b", "0", "-i", str(qcom), "-o", str(base_dtb), str(base_pp)],
                env=env, check=True, capture_output=True, text=True,
            )

            subprocess.run(
                [
                    cpp, "-nostdinc", "-I", str(AUDIO_DTSO.parent), "-I", str(REPO_ROOT / "hardware"),
                    "-I", str(qcom), "-I", str(inc),
                    "-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(AUDIO_DTSO), "-o", str(ov_pp),
                ],
                env=env, check=True, capture_output=True, text=True,
            )
            subprocess.run(
                [dtc, "-I", "dts", "-O", "dtb", "-@", "-i", str(qcom), "-o", str(ov_dtbo), str(ov_pp)],
                env=env, check=True, capture_output=True, text=True,
            )

            subprocess.run(
                [fdtoverlay, "-i", str(base_dtb), "-o", str(merged_dtb), str(ov_dtbo)],
                env=env, check=True, capture_output=True, text=True,
            )

            props = audit12["nodes"](merged_dtb.read_bytes())
            audit12["audit"](props)

            # ADSP reserved-memory no-map checks
            for mem_node in (
                "/reserved-memory/adsp-rpc-remote-heap",
                "/reserved-memory/adspslpi@89e00000",
                "/reserved-memory/q6-adsp-dtb@8d800000",
            ):
                self.assertIn("no-map", props[mem_node], f"{mem_node} must retain no-map")

            # Enabled ADSP remoteproc and both SoundWire controllers
            self.assertEqual(props["/soc@0/remoteproc@6800000"]["status"], b"okay\0")
            self.assertEqual(props["/soc@0/soundwire@6c80000"]["status"], b"okay\0")
            self.assertEqual(props["/soc@0/soundwire@6ca0000"]["status"], b"okay\0")

            # LPASS VA macro micbias supply and status
            vamacro = [n for n in props.values() if "qcom,dmic-sample-rate" in n]
            self.assertEqual(len(vamacro), 1)
            self.assertIn("vdd-micb-supply", vamacro[0])
            self.assertEqual(vamacro[0]["status"], b"okay\0")

            # Sound card model and DisplayPort0..2 DAI links
            self.assertEqual(props["/sound"]["model"], b"GLYMUR-LENOVO-Yoga-Slim7x\0")
            for idx in range(3):
                dp_node = f"/sound/displayport-{idx}-dai-link"
                self.assertIn(dp_node, props)
                self.assertEqual(props[dp_node]["link-name"], f"DisplayPort{idx} Playback\0".encode("ascii"))


if __name__ == "__main__":
    unittest.main()
