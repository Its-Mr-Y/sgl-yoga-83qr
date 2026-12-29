"""Static, DTB/overlay, and mocked host-script tests for Mahua GPU, Iris video, and CDSP FastRPC."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
OVERLAY = ROOT / "hardware/overlays/yoga-83qr-gpu-media-cdsp.dtso"
BASE_DTS = ROOT / "hardware/glymur-lenovo-yoga-slim7x.dts"
BASE_DTS_SHA = "daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c"
KCFG = ROOT / "kernel/gpu-media-cdsp.txt"
YOCTO_KCFG = ROOT / "meta-sgl-lenovo-glymur/recipes-kernel/linux/files/yoga-83qr-gpu-media.cfg"
KAS_OVERLAY = ROOT / "kas/yoga-83qr-gpu-media.yml"
GPU_CHECK = ROOT / "host/graphics/sgl-gpu-check"
CDSP_CHECK = ROOT / "host/graphics/sgl-cdsp-check"
MOONLIGHT = ROOT / "host/remote/sgl-moonlight"
ALPINE_PKGS = ROOT / "host/desktop/alpine-packages.txt"

check_dt = runpy.run_path(str(SCRIPTS / "check-gpu-cdsp-dt.py"))
audit_v12 = runpy.run_path(str(SCRIPTS / "audit-v12.py"))
mahua = runpy.run_path(str(SCRIPTS / "mahua.py"))

SWARM_TOOLS_BIN = Path.home() / "sgl-swarm/tools/root/usr/bin"
UPSTREAM_V74 = Path.home() / "sgl-swarm/upstream-ref/v7.4"


def _find_tool(name):
    found = shutil.which(name)
    if found:
        return found
    candidate = SWARM_TOOLS_BIN / name
    if candidate.is_file():
        return str(candidate)
    return None


def _tool_env():
    env = os.environ.copy()
    tools_root = Path.home() / "sgl-swarm/tools/root"
    if tools_root.is_dir():
        env["PATH"] = f"{tools_root}/usr/bin:{tools_root}/bin:{env.get('PATH', '')}"
        ld = env.get("LD_LIBRARY_PATH", "")
        extra_ld = f"{tools_root}/usr/lib/x86_64-linux-gnu:{tools_root}/usr/lib"
        env["LD_LIBRARY_PATH"] = f"{extra_ld}:{ld}" if ld else extra_ld
    return env


def _pack_u32(*vals):
    return struct.pack(f">{len(vals)}I", *vals)


def _pack_u64(*vals):
    return struct.pack(f">{len(vals)}Q", *vals)


def _pack_strlist(*items):
    return b"".join(item.encode("ascii") + b"\0" for item in items)


def _pad4(data):
    rem = len(data) % 4
    return data if rem == 0 else data + b"\0" * (4 - rem)


def _build_dtb(props):
    """Serialize a path->prop_dict mapping into a valid flattened DTB blob."""
    tree = {}
    for path, node_props in props.items():
        parts = [] if path == "/" else path.strip("/").split("/")
        cur = tree
        for part in parts:
            cur = cur.setdefault(part, {})
        cur["__props__"] = node_props

    strings = bytearray()
    str_offsets = {}

    def intern(name):
        if name not in str_offsets:
            str_offsets[name] = len(strings)
            strings.extend(name.encode("ascii") + b"\0")
        return str_offsets[name]

    struct_blk = bytearray()

    def emit(name, node):
        struct_blk.extend(_pack_u32(1))
        struct_blk.extend(_pad4(name.encode("ascii") + b"\0"))
        for k, v in node.get("__props__", {}).items():
            struct_blk.extend(_pack_u32(3))
            struct_blk.extend(_pack_u32(len(v), intern(k)))
            struct_blk.extend(_pad4(v))
        for child_name, child in node.items():
            if child_name != "__props__":
                emit(child_name, child)
        struct_blk.extend(_pack_u32(2))

    emit("", tree)
    struct_blk.extend(_pack_u32(9))

    header_size = 40
    mem_rsv_size = 16  # single terminating (0, 0) entry
    off_mem_rsv = header_size
    off_struct = off_mem_rsv + mem_rsv_size
    off_strings = off_struct + len(struct_blk)
    total_size = off_strings + len(strings)

    header = struct.pack(
        ">10I",
        0xD00DFEED,
        total_size,
        off_struct,
        off_strings,
        off_mem_rsv,
        17,  # version
        16,  # last_comp_version
        0,   # boot_cpuid_phys
        len(strings),
        len(struct_blk),
    )
    return header + (b"\0" * mem_rsv_size) + bytes(struct_blk) + bytes(strings)


def _valid_mahua_props():
    """Construct a minimal valid DTB property dictionary satisfying check-gpu-cdsp-dt.py."""
    adreno_smmu_ph = 0x10
    gpu_opp_ph = 0x11
    gmu_opp_ph = 0x12
    gmu_ph = 0x13
    sleep_clk_ph = 0x14
    rpmhcc_ph = 0x15
    apps_smmu_ph = 0x20
    cdsp_mem_ph = 0x21
    cdsp_dtb_ph = 0x22

    props = {
        "/": {
            "compatible": _pack_strlist("lenovo,yoga-slim7x-gen11", "qcom,mahua"),
        },
        "/clocks": {},
        "/clocks/sleep-clk": {
            "compatible": _pack_strlist("fixed-clock"),
            "phandle": _pack_u32(sleep_clk_ph),
        },
        "/soc@0": {},
        "/soc@0/clock-controller@aaf0000": {
            "compatible": _pack_strlist("qcom,glymur-videocc"),
            "clocks": _pack_u32(rpmhcc_ph, 0, rpmhcc_ph, 1, sleep_clk_ph),
        },
        "/soc@0/clock-controller@15220000": {
            "compatible": _pack_strlist("qcom,glymur-av1ecc"),
            "reg": _pack_u32(0, 0x15220000, 0, 0x14000),
            "#clock-cells": _pack_u32(1),
            "#reset-cells": _pack_u32(1),
            "#power-domain-cells": _pack_u32(1),
        },
        "/soc@0/iommu@3da0000": {
            "compatible": _pack_strlist("qcom,glymur-smmu-500", "qcom,adreno-smmu", "arm,mmu-500"),
            "reg": _pack_u32(0, 0x03DA0000, 0, 0x40000),
            "#iommu-cells": _pack_u32(2),
            "#global-interrupts": _pack_u32(1),
            "interrupts": b"\0" * (7 * 12),
            "clock-names": _pack_strlist("ahb", "bus", "hlos"),
            "clocks": _pack_u32(1, 2, 3),
            "power-domains": _pack_u32(1, 0),
            "dma-coherent": b"",
            "phandle": _pack_u32(adreno_smmu_ph),
        },
        "/soc@0/gpu@3d00000": {
            "compatible": _pack_strlist("qcom,adreno-44060000", "qcom,adreno"),
            "reg": _pack_u32(0, 0x03D00000, 0, 0x6C000, 0, 0x03D9E000, 0, 0x2000),
            "reg-names": _pack_strlist("kgsl_3d0_reg_memory", "cx_mem"),
            "qcom,gmu": _pack_u32(gmu_ph),
            "iommus": _pack_u32(adreno_smmu_ph, 0, 0, adreno_smmu_ph, 1, 0),
            "operating-points-v2": _pack_u32(gpu_opp_ph),
        },
        "/soc@0/gpu@3d00000/opp-table": {
            "compatible": _pack_strlist("operating-points-v2-adreno", "operating-points-v2"),
            "phandle": _pack_u32(gpu_opp_ph),
        },
        "/soc@0/gpu@3d00000/opp-table/opp-400000000": {
            "opp-hz": _pack_u64(400000000),
            "opp-level": _pack_u32(64),
            "opp-peak-kBps": _pack_u32(4000000),
            "opp-supported-hw": _pack_u32(0x1),
            "qcom,opp-acd-level": _pack_u32(0x880011),
        },
        "/soc@0/gpu@3d00000/opp-table/opp-800000000": {
            "opp-hz": _pack_u64(800000000),
            "opp-level": _pack_u32(192),
            "opp-peak-kBps": _pack_u32(8000000),
            "opp-supported-hw": _pack_u32(0x1),
            "qcom,opp-acd-level": _pack_u32(0x880022),
        },
        "/soc@0/gmu@3d6c000": {
            "compatible": _pack_strlist("qcom,adreno-gmu-x285.0", "qcom,adreno-gmu"),
            "reg": _pack_u32(0, 0x03D6C000, 0, 0x32000),
            "iommus": _pack_u32(adreno_smmu_ph, 5, 0),
            "clock-names": _pack_strlist("ahb", "gmu", "cxo", "memnoc", "hub", "rscc"),
            "power-domain-names": _pack_strlist("cx", "gx"),
            "operating-points-v2": _pack_u32(gmu_opp_ph),
            "phandle": _pack_u32(gmu_ph),
        },
        "/soc@0/gmu@3d6c000/opp-table": {
            "compatible": _pack_strlist("operating-points-v2"),
            "phandle": _pack_u32(gmu_opp_ph),
        },
        "/soc@0/gmu@3d6c000/opp-table/opp-200000000": {
            "opp-hz": _pack_u64(200000000),
            "opp-level": _pack_u32(48),
        },
        "/soc@0/iommu@15000000": {
            "compatible": _pack_strlist("qcom,glymur-smmu-500", "arm,mmu-500"),
            "phandle": _pack_u32(apps_smmu_ph),
        },
        "/reserved-memory": {},
        "/reserved-memory/cdsp@8d900000": {
            "reg": _pack_u32(0, 0x8D900000, 0, 0x4000000),
            "no-map": b"",
            "phandle": _pack_u32(cdsp_mem_ph),
        },
        "/reserved-memory/q6-cdsp-dtb@91900000": {
            "reg": _pack_u32(0, 0x91900000, 0, 0x80000),
            "no-map": b"",
            "phandle": _pack_u32(cdsp_dtb_ph),
        },
        "/soc@0/remoteproc@32300000": {
            "compatible": _pack_strlist("qcom,glymur-cdsp-pas", "qcom,sm8550-cdsp-pas"),
            "firmware-name": _pack_strlist(
                "qcom/glymur/LENOVO/83QR/qccdsp8480.mbn",
                "qcom/glymur/LENOVO/83QR/cdsp_dtbs.elf",
            ),
            "iommus": _pack_u32(apps_smmu_ph, 0x2400, 0x400),
            "memory-region": _pack_u32(cdsp_mem_ph, cdsp_dtb_ph),
        },
        "/soc@0/remoteproc@32300000/glink-edge": {
            "qcom,remote-pid": _pack_u32(5),
            "label": _pack_strlist("cdsp"),
        },
        "/soc@0/remoteproc@32300000/glink-edge/fastrpc": {
            "compatible": _pack_strlist("qcom,glymur-fastrpc", "qcom,kaanapali-fastrpc"),
            "qcom,glink-channels": _pack_strlist("fastrpcglink-apps-dsp"),
            "label": _pack_strlist("cdsp"),
            "#address-cells": _pack_u32(1),
            "#size-cells": _pack_u32(0),
        },
    }
    for cb_id in (1, 2, 3, 4, 5, 6, 7, 8, 0xC, 0xD, 0xE):
        props[f"/soc@0/remoteproc@32300000/glink-edge/fastrpc/compute-cb@{cb_id:x}"] = {
            "compatible": _pack_strlist("qcom,fastrpc-compute-cb"),
            "reg": _pack_u32(cb_id),
            "dma-coherent": b"",
            "iommus": _pack_u32(
                apps_smmu_ph, 0x2400 | cb_id, 0x440,
                apps_smmu_ph, 0x1960 | cb_id, 0x0,
                apps_smmu_ph, 0x19C0 | cb_id, 0x0,
            ),
        }
    return props


class CheckGpuCdspDtTests(unittest.TestCase):
    def test_valid_dtb_passes_api_and_cli(self):
        props = _valid_mahua_props()
        dtb_bytes = _build_dtb(props)
        summary = check_dt["check_dtb"](dtb_bytes)
        self.assertEqual(summary["gpu_compatible"][0], "qcom,adreno-44060000")
        self.assertEqual(summary["gmu_compatible"][0], "qcom,adreno-gmu-x285.0")
        self.assertEqual(summary["gpu_opp_count"], 2)
        self.assertEqual(summary["cdsp_compute_cbs"], [1, 2, 3, 4, 5, 6, 7, 8, 12, 13, 14])

        with tempfile.TemporaryDirectory() as tmp:
            dtb_path = Path(tmp) / "mahua.dtb"
            dtb_path.write_bytes(dtb_bytes)
            proc = subprocess.run(
                ["python3", str(SCRIPTS / "check-gpu-cdsp-dt.py"), str(dtb_path), "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["errors"], [])

    def test_rejects_glymur_gpu_and_gmu_ids(self):
        props = _valid_mahua_props()
        props["/soc@0/gpu@3d00000"]["compatible"] = _pack_strlist("qcom,adreno-44070001", "qcom,adreno")
        props["/soc@0/gmu@3d6c000"]["compatible"] = _pack_strlist("qcom,adreno-gmu-x285.1", "qcom,adreno-gmu")
        errs, _ = check_dt["collect_errors"](props)
        joined = "\n".join(errs)
        self.assertIn("qcom,adreno-44060000", joined)
        self.assertIn("qcom,adreno-gmu-x285.0", joined)

    def test_rejects_glymur_root_compatible(self):
        props = _valid_mahua_props()
        props["/"]["compatible"] = _pack_strlist("lenovo,yoga-slim7x-gen11", "qcom,glymur")
        with self.assertRaises(ValueError):
            check_dt["audit"](props)

    def test_rejects_non_monotonic_gpu_opp(self):
        props = _valid_mahua_props()
        props["/soc@0/gpu@3d00000/opp-table/opp-800000000"]["opp-level"] = _pack_u32(32)
        errs, _ = check_dt["collect_errors"](props)
        self.assertTrue(any("opp-level decreases" in err for err in errs), errs)

    def test_rejects_secure_cb9_and_bad_sid(self):
        props = _valid_mahua_props()
        props["/soc@0/remoteproc@32300000/glink-edge/fastrpc/compute-cb@9"] = {
            "compatible": _pack_strlist("qcom,fastrpc-compute-cb"),
            "reg": _pack_u32(9),
            "dma-coherent": b"",
            "iommus": _pack_u32(0x20, 0x2409, 0x440, 0x20, 0x1969, 0x0, 0x20, 0x19C9, 0x0),
        }
        errs, _ = check_dt["collect_errors"](props)
        self.assertTrue(any("compute-cb@9" in err for err in errs), errs)

        props2 = _valid_mahua_props()
        props2["/soc@0/remoteproc@32300000/glink-edge/fastrpc/compute-cb@c"]["iommus"] = _pack_u32(
            0x20, 0x240B, 0x440, 0x20, 0x196C, 0x0, 0x20, 0x19CC, 0x0
        )
        errs2, _ = check_dt["collect_errors"](props2)
        self.assertTrue(any("compute-cb iommus mismatch" in err for err in errs2), errs2)

    def test_cli_fails_with_json_on_invalid_dtb(self):
        props = _valid_mahua_props()
        props["/soc@0/gpu@3d00000"]["compatible"] = _pack_strlist("qcom,adreno-44070001", "qcom,adreno")
        with tempfile.TemporaryDirectory() as tmp:
            dtb_path = Path(tmp) / "bad.dtb"
            dtb_path.write_bytes(_build_dtb(props))
            proc = subprocess.run(
                ["python3", str(SCRIPTS / "check-gpu-cdsp-dt.py"), str(dtb_path), "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["ok"])
            self.assertTrue(any("qcom,adreno-44060000" in err for err in payload["errors"]))

    def test_rejects_wrong_cdsp_firmware_name(self):
        props = _valid_mahua_props()
        props["/soc@0/remoteproc@32300000"]["firmware-name"] = _pack_strlist("qcom/glymur/wrong.mbn")
        errs, _ = check_dt["collect_errors"](props)
        self.assertTrue(any("firmware-name" in err for err in errs), errs)

    def test_rejects_missing_av1ecc_and_videocc_sleep_clk(self):
        props = _valid_mahua_props()
        del props["/soc@0/clock-controller@15220000"]
        props["/soc@0/clock-controller@aaf0000"]["clocks"] = _pack_u32(0x15, 0, 0x15, 1)
        errs, _ = check_dt["collect_errors"](props)
        joined = "\n".join(errs)
        self.assertIn("clock-controller@15220000", joined)
        self.assertIn("sleep_clk", joined)


class OverlayAndKconfigTests(unittest.TestCase):
    def test_base_dts_unmodified_and_kconfig_clean(self):
        self.assertEqual(hashlib.sha256(BASE_DTS.read_bytes()).hexdigest(), BASE_DTS_SHA)
        overlay_text = OVERLAY.read_text()
        self.assertTrue(overlay_text.lstrip("/ ").splitlines()[0].startswith("/dts-v1/;") or "/dts-v1/;" in overlay_text)
        self.assertIn("/plugin/;", overlay_text)
        self.assertIn('compatible = "qcom,adreno-44060000", "qcom,adreno";', overlay_text)
        self.assertIn('compatible = "qcom,adreno-gmu-x285.0", "qcom,adreno-gmu";', overlay_text)
        self.assertIn("av1ecc: clock-controller@15220000", overlay_text)
        self.assertNotIn("compute-cb@9", overlay_text.split("/* compute-cb@9")[0])
        for cb in ("1", "2", "3", "4", "5", "6", "7", "8", "c", "d", "e"):
            self.assertIn(f"compute-cb@{cb}", overlay_text)

        syms = [ln.strip() for ln in KCFG.read_text().splitlines() if ln.strip() and not ln.strip().startswith("#")]
        for req in ("DRM_MSM", "DRM_MSM_GPU_STATE", "VIDEO_QCOM_IRIS", "QCOM_FASTRPC", "DMABUF_HEAPS"):
            self.assertIn(req, syms)
        self.assertFalse(any("=" in s for s in syms))

    def test_kas_overlay_and_yocto_kconfig_fragment(self):
        syms = [ln.strip() for ln in KCFG.read_text().splitlines() if ln.strip() and not ln.strip().startswith("#")]
        cfg_text = YOCTO_KCFG.read_text()
        cfg_lines = [ln.strip() for ln in cfg_text.splitlines() if ln.strip()]
        for sym in syms:
            self.assertIn(f"CONFIG_{sym}=y", cfg_lines)
        cfg_syms = [
            ln[len("CONFIG_"):-len("=y")]
            for ln in cfg_lines
            if ln.startswith("CONFIG_") and ln.endswith("=y")
        ]
        self.assertEqual(set(syms), set(cfg_syms))
        for prereq in (
            "CLK_GLYMUR_VIDEOCC", "CLK_GLYMUR_AV1ECC",
            "MEDIA_PLATFORM_SUPPORT", "MEDIA_PLATFORM_DRIVERS", "VIDEO_DEV", "V4L2_MEM2MEM_DEV",
            "REMOTEPROC", "QCOM_Q6V5_PAS", "QCOM_SMP2P", "RPMSG", "RPMSG_QCOM_GLINK_SMEM",
            "CMA", "DMA_CMA", "DMABUF_HEAPS_SYSTEM", "DMABUF_HEAPS_CMA",
        ):
            self.assertIn(prereq, syms)
        self.assertIn("# CONFIG_MODULES is not set", cfg_lines)
        self.assertFalse(any(ln.endswith("=m") for ln in cfg_lines if not ln.startswith("#")))

        kas_text = KAS_OVERLAY.read_text()
        try:
            import yaml
            kas_data = yaml.safe_load(kas_text)
            self.assertEqual(kas_data["header"]["version"], 14)
            hdr = kas_data["local_conf_header"]
            self.assertIn("opengl", hdr["yoga_desktop"])
            self.assertIn("vulkan", hdr["yoga_desktop"])
            gpu_media = hdr["yoga_gpu_media"]
        except ImportError:
            gpu_media = kas_text

        self.assertIn("gallium", gpu_media)
        self.assertIn("freedreno", gpu_media)
        self.assertIn("vulkan", gpu_media)
        self.assertIn("IMAGE_INSTALL:append:pn-sgl-yoga-desktop", gpu_media)
        self.assertIn("IMAGE_INSTALL:append:pn-sgl-yoga-wifi", gpu_media)
        self.assertIn("IMAGE_INSTALL:append:pn-sgl-yoga-luks-desktop", gpu_media)
        self.assertNotIn("pn-sgl-yoga-install", gpu_media)
        self.assertNotIn("pn-sgl-yoga-rescue", gpu_media)

    def test_dtc_and_fdtoverlay_on_mahua_v74(self):
        cpp = _find_tool("cpp-13") or _find_tool("cpp")
        dtc = _find_tool("dtc")
        fdtoverlay = _find_tool("fdtoverlay")
        qcom = UPSTREAM_V74 / "arch/arm64/boot/dts/qcom"
        inc = UPSTREAM_V74 / "include"
        if not (cpp and dtc and fdtoverlay and qcom.is_dir() and inc.is_dir()):
            self.skipTest("cpp/dtc/fdtoverlay or upstream-ref/v7.4 not available in this environment")

        env = _tool_env()
        with tempfile.TemporaryDirectory(prefix="sgl_dt_test_") as tmp:
            tdir = Path(tmp)
            base_dts = tdir / "mahua-base.dts"
            base_pp = tdir / "mahua-base.pp"
            base_dtb = tdir / "mahua-base.dtb"
            base_dts.write_text(mahua["adapt"](BASE_DTS.read_text()))

            subprocess.run(
                [cpp, "-nostdinc", "-I", str(qcom), "-I", str(inc),
                 "-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(base_dts), "-o", str(base_pp)],
                env=env, check=True, capture_output=True, text=True,
            )
            subprocess.run(
                [dtc, "-I", "dts", "-O", "dtb", "-@", "-b", "0", "-i", str(qcom),
                 "-o", str(base_dtb), str(base_pp)],
                env=env, check=True, capture_output=True, text=True,
            )

            ov_pp = tdir / "overlay.pp"
            ov_dtbo = tdir / "overlay.dtbo"
            subprocess.run(
                [cpp, "-nostdinc", "-I", str(OVERLAY.parent), "-I", str(qcom), "-I", str(inc),
                 "-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(OVERLAY), "-o", str(ov_pp)],
                env=env, check=True, capture_output=True, text=True,
            )
            subprocess.run(
                [dtc, "-I", "dts", "-O", "dtb", "-@", "-i", str(qcom), "-i", str(OVERLAY.parent),
                 "-o", str(ov_dtbo), str(ov_pp)],
                env=env, check=True, capture_output=True, text=True,
            )

            merged = tdir / "mahua-merged.dtb"
            subprocess.run(
                [fdtoverlay, "-i", str(base_dtb), "-o", str(merged), str(ov_dtbo)],
                env=env, check=True, capture_output=True, text=True,
            )

            merged_bytes = merged.read_bytes()
            props = audit_v12["nodes"](merged_bytes)
            audit_v12["audit"](props)
            summary = check_dt["check_dtb"](merged_bytes)
            self.assertEqual(summary["gpu_compatible"], ["qcom,adreno-44060000", "qcom,adreno"])
            self.assertEqual(summary["gmu_compatible"], ["qcom,adreno-gmu-x285.0", "qcom,adreno-gmu"])
            self.assertEqual(summary["cdsp_compute_cbs"], [1, 2, 3, 4, 5, 6, 7, 8, 12, 13, 14])

            # Check videocc sleep_clk addition (2 rpmhcc 2-cell phandles + 1 sleep_clk 1-cell phandle = 20B) and av1ecc.
            videocc = props["/soc@0/clock-controller@aaf0000"]
            self.assertEqual(len(videocc["clocks"]), 20)
            av1ecc = props["/soc@0/clock-controller@15220000"]
            self.assertEqual(av1ecc["compatible"], b"qcom,glymur-av1ecc\0")
            self.assertEqual(struct.unpack(">4I", av1ecc["reg"]), (0, 0x15220000, 0, 0x14000))

            cli = subprocess.run(
                ["python3", str(SCRIPTS / "check-gpu-cdsp-dt.py"), str(merged), "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(cli.returncode, 0, cli.stderr)
            self.assertTrue(json.loads(cli.stdout)["ok"])


class HostScriptsTests(unittest.TestCase):
    def test_shell_syntax_and_cli_flags(self):
        for script in (GPU_CHECK, CDSP_CHECK, MOONLIGHT):
            with self.subTest(script=script.name):
                res = subprocess.run(["sh", "-n", str(script)], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stderr)

        for script in (GPU_CHECK, CDSP_CHECK):
            help_res = subprocess.run(["sh", str(script), "--help"], capture_output=True, text=True)
            self.assertEqual(help_res.returncode, 0)
            self.assertIn("Usage:", help_res.stdout)
            bad_res = subprocess.run(["sh", str(script), "--invalid-flag"], capture_output=True, text=True)
            self.assertEqual(bad_res.returncode, 2)

        moonlight_txt = MOONLIGHT.read_text()
        self.assertIn("QT_QUICK_BACKEND software", moonlight_txt)
        alpine_pkgs = set(ALPINE_PKGS.read_text().split())
        for pkg in ("mesa-dri-gallium", "mesa-utils", "moonlight-qt", "bubblewrap"):
            self.assertIn(pkg, alpine_pkgs)

    def test_sgl_gpu_check_mock_fallback_and_populated_sysfs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sys_dir = root / "sys"
            dev_dir = root / "dev"
            etc_dir = root / "etc"
            fw_dir = root / "fw"
            alpine_dir = root / "alpine"
            for d in (sys_dir, dev_dir, etc_dir, fw_dir, alpine_dir):
                d.mkdir()

            env = os.environ.copy()
            env.update({
                "SGL_SYS_DIR": str(sys_dir),
                "SGL_DEV_DIR": str(dev_dir),
                "SGL_ETC_DIR": str(etc_dir),
                "SGL_FW_DIR": str(fw_dir),
                "SGL_ALPINE_ROOT": str(alpine_dir),
                "SGL_MOONLIGHT_BIN": str(MOONLIGHT),
                "DISPLAY": "",
            })

            empty_res = subprocess.run(["sh", str(GPU_CHECK)], env=env, capture_output=True, text=True)
            self.assertEqual(empty_res.returncode, 0)
            self.assertIn("STATUS: SAFE_SOFTWARE_FALLBACK", empty_res.stdout)

            req_res = subprocess.run(["sh", str(GPU_CHECK), "--require-hw"], env=env, capture_output=True, text=True)
            self.assertEqual(req_res.returncode, 1)

            # Populate Mahua DT, DRM sysfs, Iris V4L2, firmware, Alpine Mesa/Turnip, and Xorg fallback.
            dt_soc = sys_dir / "firmware/devicetree/base/soc@0"
            (dt_soc / "gpu@3d00000").mkdir(parents=True)
            (dt_soc / "gmu@3d6c000").mkdir(parents=True)
            (dt_soc / "clock-controller@aaf0000").mkdir(parents=True)
            (dt_soc / "clock-controller@15220000").mkdir(parents=True)
            (sys_dir / "firmware/devicetree/base/compatible").write_bytes(b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0")
            (dt_soc / "gpu@3d00000/compatible").write_bytes(b"qcom,adreno-44060000\0qcom,adreno\0")
            (dt_soc / "gmu@3d6c000/compatible").write_bytes(b"qcom,adreno-gmu-x285.0\0qcom,adreno-gmu\0")
            (dt_soc / "clock-controller@aaf0000/compatible").write_bytes(b"qcom,glymur-videocc\0")
            (dt_soc / "clock-controller@15220000/compatible").write_bytes(b"qcom,glymur-av1ecc\0")

            (sys_dir / "module/msm").mkdir(parents=True)
            (sys_dir / "bus/platform/drivers/msm").mkdir(parents=True)
            v4l = sys_dir / "class/video4linux/video0"
            v4l.mkdir(parents=True)
            (v4l / "name").write_text("qcom-iris-decoder\n")

            (fw_dir / "qcom").mkdir(parents=True)
            (fw_dir / "qcom/gen80100_sqe.fw").write_bytes(b"dummy-sqe")

            (alpine_dir / "usr/lib/dri").mkdir(parents=True)
            (alpine_dir / "usr/lib/dri/msm_dri.so").write_bytes(b"")
            (alpine_dir / "usr/share/vulkan/icd.d").mkdir(parents=True)
            (alpine_dir / "usr/share/vulkan/icd.d/freedreno_icd.aarch64.json").write_text("{}")

            (etc_dir / "X11/xorg.conf.d").mkdir(parents=True)
            (etc_dir / "X11/xorg.conf.d/20-yoga.conf").write_text(
                'Section "Device"\n  Driver "modesetting"\n  Option "AccelMethod" "none"\nEndSection\n'
            )

            pop_res = subprocess.run(["sh", str(GPU_CHECK)], env=env, capture_output=True, text=True)
            self.assertEqual(pop_res.returncode, 0, pop_res.stderr)
            self.assertIn("[OK]   gpu@3d00000", pop_res.stdout)
            self.assertIn("[OK]   gmu@3d6c000", pop_res.stdout)
            self.assertIn("[OK]   clock-controller@aaf0000", pop_res.stdout)
            self.assertIn("[OK]   clock-controller@15220000", pop_res.stdout)
            self.assertIn("[OK]   gen80100_sqe.fw found", pop_res.stdout)
            self.assertIn("sqe_fw=1, gl=1, vk=1, iris_v4l2=1", pop_res.stdout)
            self.assertIn("20-yoga.conf", pop_res.stdout)
            self.assertIn("XFCE safe modesetting/none=1", pop_res.stdout)
            self.assertIn("Moonlight software backend=1", pop_res.stdout)

            # Verify DRM connector sub-entries (e.g. card0-eDP-1) are ignored cleanly.
            (sys_dir / "class/drm/card0-eDP-1").mkdir(parents=True)
            # Verify mocked bwrap invocation receives --die-with-parent and XAUTHORITY bindings.
            (alpine_dir / "lib").mkdir(parents=True)
            (alpine_dir / "usr/bin").mkdir(parents=True)
            ld_musl = alpine_dir / "lib/ld-musl-aarch64.so.1"
            ld_musl.write_text("#!/bin/sh\nshift 2\nexec \"$@\"\n")
            ld_musl.chmod(0o755)
            bwrap_stub = alpine_dir / "usr/bin/bwrap"
            bwrap_stub.write_text("#!/bin/sh\nprintf 'OpenGL renderer: %s\\n' \"$*\"\n")
            bwrap_stub.chmod(0o755)
            glxinfo_stub = alpine_dir / "usr/bin/glxinfo"
            glxinfo_stub.write_text("#!/bin/sh\nexit 0\n")
            glxinfo_stub.chmod(0o755)
            stub_bin = root / "stub_bin"
            stub_bin.mkdir()
            for tool in ("sh", "tr", "sed", "grep", "cat", "basename", "readlink", "wc", "find", "head", "timeout"):
                found = shutil.which(tool)
                if found:
                    (stub_bin / tool).symlink_to(found)
            xauth = root / "test.Xauthority"
            xauth.write_bytes(b"auth")
            env_bwrap = env.copy()
            env_bwrap["DISPLAY"] = ":0"
            env_bwrap["XAUTHORITY"] = str(xauth)
            env_bwrap["PATH"] = str(stub_bin)
            bwrap_res = subprocess.run(["/bin/sh", str(GPU_CHECK)], env=env_bwrap, capture_output=True, text=True)
            self.assertEqual(bwrap_res.returncode, 0, bwrap_res.stderr)
            self.assertNotIn("card0-eDP-1", bwrap_res.stdout)
            self.assertIn("--die-with-parent", bwrap_res.stdout)
            self.assertIn("--setenv XAUTHORITY /tmp/.Xauthority", bwrap_res.stdout)
            self.assertIn("/usr/bin/glxinfo -B", bwrap_res.stdout)

            # Verify Glymur DT IDs trigger a warning rather than Mahua OK.
            (dt_soc / "gpu@3d00000/compatible").write_bytes(b"qcom,adreno-44070001\0qcom,adreno\0")
            warn_res = subprocess.run(["sh", str(GPU_CHECK)], env=env, capture_output=True, text=True)
            self.assertIn("[WARN] gpu@3d00000", warn_res.stdout)

    def test_sgl_cdsp_check_mock_states(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sys_dir = root / "sys"
            dev_dir = root / "dev"
            fw_dir = root / "fw"
            for d in (sys_dir, dev_dir, fw_dir):
                d.mkdir()

            env = os.environ.copy()
            env.update({
                "SGL_SYS_DIR": str(sys_dir),
                "SGL_DEV_DIR": str(dev_dir),
                "SGL_FW_DIR": str(fw_dir),
            })

            miss_res = subprocess.run(["sh", str(CDSP_CHECK)], env=env, capture_output=True, text=True)
            self.assertEqual(miss_res.returncode, 0)
            self.assertIn("STATUS: CDSP_NOT_READY", miss_res.stdout)
            req_miss = subprocess.run(["sh", str(CDSP_CHECK), "--require-cdsp"], env=env, capture_output=True, text=True)
            self.assertEqual(req_miss.returncode, 1)

            # Populate DT, running remoteproc, 83QR CDSP firmware, /dev/fastrpc-cdsp, and dma_heap.
            fastrpc_dt = sys_dir / "firmware/devicetree/base/soc@0/remoteproc@32300000/glink-edge/fastrpc"
            fastrpc_dt.mkdir(parents=True)
            (sys_dir / "firmware/devicetree/base/soc@0/remoteproc@32300000/compatible").write_bytes(
                b"qcom,glymur-cdsp-pas\0qcom,sm8550-cdsp-pas\0"
            )
            (fastrpc_dt / "compatible").write_bytes(b"qcom,glymur-fastrpc\0qcom,kaanapali-fastrpc\0")
            (fastrpc_dt / "label").write_bytes(b"cdsp\0")
            for cb in ("1", "2", "3", "4", "5", "6", "7", "8", "c", "d", "e"):
                (fastrpc_dt / f"compute-cb@{cb}").mkdir()

            rp0 = sys_dir / "class/remoteproc/remoteproc0"
            (rp0 / "device/of_node").mkdir(parents=True)
            (rp0 / "name").write_text("32300000.remoteproc\n")
            (rp0 / "state").write_text("running\n")
            (rp0 / "firmware").write_text("qcom/glymur/LENOVO/83QR/qccdsp8480.mbn\n")
            (rp0 / "device/of_node/compatible").write_bytes(b"qcom,glymur-cdsp-pas\0")

            fw_83qr = fw_dir / "qcom/glymur/LENOVO/83QR"
            fw_83qr.mkdir(parents=True)
            (fw_83qr / "qccdsp8480.mbn").write_bytes(b"mbn")
            (fw_83qr / "cdsp_dtbs.elf").write_bytes(b"elf")

            (dev_dir / "fastrpc-cdsp").write_bytes(b"")
            (dev_dir / "dma_heap").mkdir()
            (dev_dir / "dma_heap/system").write_bytes(b"")

            ready_res = subprocess.run(["sh", str(CDSP_CHECK), "--require-cdsp"], env=env, capture_output=True, text=True)
            self.assertEqual(ready_res.returncode, 0, ready_res.stderr)
            self.assertIn("compute-cb count=11", ready_res.stdout)
            self.assertIn("STATUS: CDSP_FASTRPC_READY (remoteproc_running=1, fastrpc_dev=1, cdsp_fw=1)", ready_res.stdout)

            # Offline remoteproc must fail --require-cdsp even if device node exists.
            (rp0 / "state").write_text("offline\n")
            off_res = subprocess.run(["sh", str(CDSP_CHECK), "--require-cdsp"], env=env, capture_output=True, text=True)
            self.assertEqual(off_res.returncode, 1)
            self.assertIn("STATUS: CDSP_NOT_READY", off_res.stdout)


if __name__ == "__main__":
    unittest.main()
