#!/usr/bin/env python3
"""Verify a compiled Mahua DTB has Adreno X2-85 GPU/GMU, OPP table, SMMU, and CDSP FastRPC nodes.

Pure Python using the flattened DTB parser in scripts/audit-v12.py; requires no external
dtc/fdtget binary at runtime.
"""
import argparse
import json
from pathlib import Path
import runpy
import struct
import sys

nodes = runpy.run_path(str(Path(__file__).with_name("audit-v12.py")))["nodes"]

GPU_PATH = "/soc@0/gpu@3d00000"
GPU_OPP_PATH = f"{GPU_PATH}/opp-table"
GMU_PATH = "/soc@0/gmu@3d6c000"
GMU_OPP_PATH = f"{GMU_PATH}/opp-table"
ADRENO_SMMU_PATH = "/soc@0/iommu@3da0000"
VIDEOCC_PATH = "/soc@0/clock-controller@aaf0000"
AV1ECC_PATH = "/soc@0/clock-controller@15220000"
CDSP_PATH = "/soc@0/remoteproc@32300000"
CDSP_GLINK_PATH = f"{CDSP_PATH}/glink-edge"
CDSP_FASTRPC_PATH = f"{CDSP_GLINK_PATH}/fastrpc"

EXPECTED_CDSP_FW = [
    "qcom/glymur/LENOVO/83QR/qccdsp8480.mbn",
    "qcom/glymur/LENOVO/83QR/cdsp_dtbs.elf",
]
EXPECTED_CDSP_CBS = (1, 2, 3, 4, 5, 6, 7, 8, 0xC, 0xD, 0xE)


def _strlist(raw):
    """Decode a NUL-terminated DTB stringlist property."""
    if not raw or not raw.endswith(b"\0"):
        raise ValueError("property is not a NUL-terminated stringlist")
    return [part.decode("ascii") for part in raw[:-1].split(b"\0")]


def _u32(raw, name="property"):
    """Decode a single big-endian 32-bit cell."""
    if len(raw) != 4:
        raise ValueError(f"{name}: expected 4 bytes, got {len(raw)}")
    return struct.unpack(">I", raw)[0]


def _u64(raw, name="property"):
    """Decode a single big-endian 64-bit cell."""
    if len(raw) != 8:
        raise ValueError(f"{name}: expected 8 bytes, got {len(raw)}")
    return struct.unpack(">Q", raw)[0]


def _u32s(raw, name="property"):
    """Decode an array of big-endian 32-bit cells."""
    if not raw or len(raw) % 4 != 0:
        raise ValueError(f"{name}: expected non-empty multiple of 4 bytes, got {len(raw)}")
    return struct.unpack(f">{len(raw) // 4}I", raw)


def _is_enabled(node):
    """Return True unless a node is explicitly disabled."""
    return node.get("status", b"okay\0") in (b"okay\0", b"ok\0")


def _direct_children(props, parent_path):
    """Return direct child (name, node_dict) pairs under parent_path."""
    prefix = parent_path + "/"
    return [
        (path[len(prefix):], node)
        for path, node in props.items()
        if path.startswith(prefix) and "/" not in path[len(prefix):]
    ]


def _phandle_index(props):
    """Map integer phandle -> node path across the parsed DTB."""
    index = {}
    for path, node in props.items():
        for key in ("phandle", "linux,phandle"):
            if key in node and len(node[key]) == 4:
                index[_u32(node[key], key)] = path
    return index


def _check_prop_strlist(node, prop, path, errs):
    """Read and decode a stringlist property, recording an error if missing or malformed."""
    if prop not in node:
        errs.append(f"{path}: missing {prop}")
        return None
    try:
        return _strlist(node[prop])
    except (ValueError, UnicodeDecodeError) as exc:
        errs.append(f"{path}: invalid {prop} ({exc})")
        return None


def _read_u32(node, prop, path, errs):
    """Read a 4-byte u32 property, recording an error if missing or malformed."""
    if prop not in node:
        errs.append(f"{path}: missing {prop}")
        return None
    try:
        return _u32(node[prop], prop)
    except ValueError as exc:
        errs.append(f"{path}: {exc}")
        return None


def _read_u32s(node, prop, path, errs):
    """Read a u32-array property, recording an error if missing or malformed."""
    if prop not in node:
        errs.append(f"{path}: missing {prop}")
        return None
    try:
        return _u32s(node[prop], prop)
    except ValueError as exc:
        errs.append(f"{path}: {exc}")
        return None


def _check_root(props, errs, summary):
    """Verify the DTB targets Mahua rather than Glymur."""
    root = props.get("/")
    if root is None:
        errs.append("missing root node '/'")
        return
    compat = _check_prop_strlist(root, "compatible", "/", errs)
    if compat is None:
        return
    summary["compatible"] = compat
    if "qcom,mahua" not in compat:
        errs.append(f"/: expected 'qcom,mahua' in compatible, got {compat}")
    if "qcom,glymur" in compat:
        errs.append(f"/: unexpected 'qcom,glymur' in Mahua DTB compatible {compat}")


def _check_adreno_smmu(props, phandles, errs, summary):
    """Verify adreno_smmu node exists, is enabled, and has valid cells/IRQs/clocks."""
    smmu = props.get(ADRENO_SMMU_PATH)
    if smmu is None:
        errs.append(f"missing {ADRENO_SMMU_PATH} (adreno_smmu)")
        return None
    if not _is_enabled(smmu):
        errs.append(f"{ADRENO_SMMU_PATH}: adreno_smmu is disabled")

    compat = _check_prop_strlist(smmu, "compatible", ADRENO_SMMU_PATH, errs)
    if compat is not None:
        for req in ("qcom,adreno-smmu", "arm,mmu-500"):
            if req not in compat:
                errs.append(f"{ADRENO_SMMU_PATH}: missing '{req}' in compatible {compat}")

    reg = _read_u32s(smmu, "reg", ADRENO_SMMU_PATH, errs)
    if reg is not None and reg != (0, 0x03DA0000, 0, 0x40000):
        errs.append(f"{ADRENO_SMMU_PATH}: unexpected reg")

    for prop, expected in (("#iommu-cells", 2), ("#global-interrupts", 1)):
        val = _read_u32(smmu, prop, ADRENO_SMMU_PATH, errs)
        if val is not None and val != expected:
            errs.append(f"{ADRENO_SMMU_PATH}: expected {prop} = <{expected}>")

    irqs = smmu.get("interrupts")
    if irqs is None or len(irqs) % 12 != 0 or len(irqs) < 7 * 12:
        count = 0 if irqs is None else len(irqs) // 12
        errs.append(
            f"{ADRENO_SMMU_PATH}: expected >= 7 GIC interrupts (global + >= 6 CBs), got {count}"
        )
    else:
        summary["adreno_smmu_irqs"] = len(irqs) // 12

    clk_names = _check_prop_strlist(smmu, "clock-names", ADRENO_SMMU_PATH, errs)
    if clk_names is not None and "hlos" not in clk_names:
        errs.append(f"{ADRENO_SMMU_PATH}: missing 'hlos' in clock-names {clk_names}")
    if "clocks" not in smmu or "power-domains" not in smmu:
        errs.append(f"{ADRENO_SMMU_PATH}: missing clocks or power-domains")
    if "dma-coherent" not in smmu:
        errs.append(f"{ADRENO_SMMU_PATH}: missing dma-coherent")

    ph_raw = smmu.get("phandle")
    if ph_raw is None or len(ph_raw) != 4:
        errs.append(f"{ADRENO_SMMU_PATH}: missing phandle")
        return None
    smmu_ph = _u32(ph_raw, "phandle")
    if phandles.get(smmu_ph) != ADRENO_SMMU_PATH:
        errs.append(f"{ADRENO_SMMU_PATH}: phandle index mismatch")
    return smmu_ph


def _check_gpu_opp_table(props, phandles, gpu, errs, summary):
    """Verify gpu_opp_table is linked from gpu and contains monotonic valid OPPs."""
    opp_table = props.get(GPU_OPP_PATH)
    if opp_table is None:
        errs.append(f"missing {GPU_OPP_PATH} (gpu_opp_table)")
        return

    if gpu is not None:
        opp_ph = _read_u32(gpu, "operating-points-v2", GPU_PATH, errs)
        if opp_ph is not None and phandles.get(opp_ph) != GPU_OPP_PATH:
            errs.append(
                f"{GPU_PATH}: operating-points-v2 phandle resolves to "
                f"{phandles.get(opp_ph)!r}, expected {GPU_OPP_PATH!r}"
            )

    compat = _check_prop_strlist(opp_table, "compatible", GPU_OPP_PATH, errs)
    if compat is not None:
        for req in ("operating-points-v2-adreno", "operating-points-v2"):
            if req not in compat:
                errs.append(f"{GPU_OPP_PATH}: missing '{req}' in compatible {compat}")

    children = _direct_children(props, GPU_OPP_PATH)
    if not children:
        errs.append(f"{GPU_OPP_PATH}: empty OPP table")
        return

    entries = []
    for name, node in children:
        cpath = f"{GPU_OPP_PATH}/{name}"
        if not name.startswith("opp-"):
            errs.append(f"{cpath}: unexpected non-opp child node")
            continue
        try:
            hz = _u64(node["opp-hz"], "opp-hz") if "opp-hz" in node else 0
            level = _u32(node["opp-level"], "opp-level") if "opp-level" in node else 0
            kbps = _u32(node["opp-peak-kBps"], "opp-peak-kBps") if "opp-peak-kBps" in node else 0
            hw = _u32(node["opp-supported-hw"], "opp-supported-hw") if "opp-supported-hw" in node else 0
        except ValueError as exc:
            errs.append(f"{cpath}: {exc}")
            continue
        if hz <= 0 or level <= 0 or kbps <= 0 or hw == 0:
            errs.append(
                f"{cpath}: invalid OPP values (hz={hz}, level={level}, kbps={kbps}, hw={hw:#x})"
            )
            continue
        if name != f"opp-{hz}":
            errs.append(f"{cpath}: node name does not match opp-hz={hz}")
        if "qcom,opp-acd-level" in node:
            try:
                if _u32(node["qcom,opp-acd-level"], "qcom,opp-acd-level") == 0:
                    errs.append(f"{cpath}: qcom,opp-acd-level must be non-zero")
            except ValueError as exc:
                errs.append(f"{cpath}: {exc}")
        entries.append((hz, level, kbps))

    entries.sort(key=lambda item: item[0])
    for prev, cur in zip(entries, entries[1:]):
        if cur[0] <= prev[0]:
            errs.append(f"{GPU_OPP_PATH}: duplicate or non-increasing opp-hz {prev[0]} -> {cur[0]}")
        if cur[1] < prev[1]:
            errs.append(f"{GPU_OPP_PATH}: opp-level decreases {prev[1]} -> {cur[1]} at {cur[0]} Hz")
        if cur[2] < prev[2]:
            errs.append(
                f"{GPU_OPP_PATH}: opp-peak-kBps decreases {prev[2]} -> {cur[2]} at {cur[0]} Hz"
            )

    if entries:
        summary["gpu_opp_count"] = len(entries)
        summary["gpu_opp_hz_range"] = [entries[0][0], entries[-1][0]]


def _check_gpu_and_gmu(props, phandles, smmu_ph, errs, summary):
    """Verify Mahua Adreno 44060000 GPU and x285.0 GMU nodes and wiring."""
    gpu = props.get(GPU_PATH)
    if gpu is None:
        errs.append(f"missing {GPU_PATH}")
    else:
        if not _is_enabled(gpu):
            errs.append(f"{GPU_PATH}: GPU node is disabled")
        compat = _check_prop_strlist(gpu, "compatible", GPU_PATH, errs)
        if compat is not None:
            summary["gpu_compatible"] = compat
            if not compat or compat[0] != "qcom,adreno-44060000" or "qcom,adreno" not in compat:
                errs.append(
                    f"{GPU_PATH}: expected Mahua compatible ['qcom,adreno-44060000', 'qcom,adreno'], "
                    f"got {compat}"
                )
        expected_reg = (0, 0x03D00000, 0, 0x6C000, 0, 0x03D9E000, 0, 0x2000)
        gpu_reg = _read_u32s(gpu, "reg", GPU_PATH, errs)
        if gpu_reg is not None and gpu_reg != expected_reg:
            errs.append(f"{GPU_PATH}: unexpected reg")
        reg_names = _check_prop_strlist(gpu, "reg-names", GPU_PATH, errs)
        if reg_names is not None and reg_names != ["kgsl_3d0_reg_memory", "cx_mem"]:
            errs.append(f"{GPU_PATH}: unexpected reg-names {reg_names}")
        gmu_ph = _read_u32(gpu, "qcom,gmu", GPU_PATH, errs)
        if gmu_ph is not None and phandles.get(gmu_ph) != GMU_PATH:
            errs.append(f"{GPU_PATH}: qcom,gmu does not resolve to {GMU_PATH}")
        if smmu_ph is not None:
            expected_iommus = (smmu_ph, 0, 0, smmu_ph, 1, 0)
            gpu_iommus = _read_u32s(gpu, "iommus", GPU_PATH, errs)
            if gpu_iommus is not None and gpu_iommus != expected_iommus:
                errs.append(f"{GPU_PATH}: expected iommus referencing adreno_smmu SIDs 0 and 1")

    gmu = props.get(GMU_PATH)
    if gmu is None:
        errs.append(f"missing {GMU_PATH}")
    else:
        if not _is_enabled(gmu):
            errs.append(f"{GMU_PATH}: GMU node is disabled")
        compat = _check_prop_strlist(gmu, "compatible", GMU_PATH, errs)
        if compat is not None:
            summary["gmu_compatible"] = compat
            if not compat or compat[0] != "qcom,adreno-gmu-x285.0" or "qcom,adreno-gmu" not in compat:
                errs.append(
                    f"{GMU_PATH}: expected Mahua GMU compatible "
                    f"['qcom,adreno-gmu-x285.0', 'qcom,adreno-gmu'], got {compat}"
                )
        gmu_reg = _read_u32s(gmu, "reg", GMU_PATH, errs)
        if gmu_reg is not None and gmu_reg != (0, 0x03D6C000, 0, 0x32000):
            errs.append(f"{GMU_PATH}: unexpected reg")
        if smmu_ph is not None:
            gmu_iommus = _read_u32s(gmu, "iommus", GMU_PATH, errs)
            if gmu_iommus is not None and gmu_iommus != (smmu_ph, 5, 0):
                errs.append(f"{GMU_PATH}: expected iommus referencing adreno_smmu SID 5")
        clk_names = _check_prop_strlist(gmu, "clock-names", GMU_PATH, errs)
        if clk_names is not None:
            for req in ("ahb", "gmu", "cxo", "memnoc", "hub", "rscc"):
                if req not in clk_names:
                    errs.append(f"{GMU_PATH}: missing '{req}' in clock-names {clk_names}")
        pd_names = _check_prop_strlist(gmu, "power-domain-names", GMU_PATH, errs)
        if pd_names is not None and pd_names != ["cx", "gx"]:
            errs.append(f"{GMU_PATH}: unexpected power-domain-names {pd_names}")
        gmu_opp_ph = _read_u32(gmu, "operating-points-v2", GMU_PATH, errs)
        if gmu_opp_ph is not None and phandles.get(gmu_opp_ph) != GMU_OPP_PATH:
            errs.append(f"{GMU_PATH}: operating-points-v2 does not resolve to {GMU_OPP_PATH}")
        elif gmu_opp_ph is not None:
            gmu_opps = _direct_children(props, GMU_OPP_PATH)
            if not gmu_opps:
                errs.append(f"{GMU_OPP_PATH}: empty GMU OPP table")
            for name, node in gmu_opps:
                if "opp-hz" not in node or "opp-level" not in node:
                    errs.append(f"{GMU_OPP_PATH}/{name}: missing opp-hz or opp-level")

    _check_gpu_opp_table(props, phandles, gpu, errs, summary)


def _check_video_clocks(props, phandles, errs, summary):
    """Verify videocc sleep_clk input and av1ecc clock controller node."""
    videocc = props.get(VIDEOCC_PATH)
    if videocc is None:
        errs.append(f"missing {VIDEOCC_PATH} (videocc)")
    else:
        vcompat = _check_prop_strlist(videocc, "compatible", VIDEOCC_PATH, errs)
        if vcompat is not None and "qcom,glymur-videocc" not in vcompat:
            errs.append(f"{VIDEOCC_PATH}: expected 'qcom,glymur-videocc' in compatible {vcompat}")
        vclks = _read_u32s(videocc, "clocks", VIDEOCC_PATH, errs)
        if vclks is not None:
            if len(vclks) < 5:
                errs.append(f"{VIDEOCC_PATH}: expected 3 clock specifiers (>=5 cells with sleep_clk), got {len(vclks)} cells")
            else:
                sleep_path = phandles.get(vclks[-1])
                if sleep_path != "/clocks/sleep-clk":
                    errs.append(f"{VIDEOCC_PATH}: trailing clock phandle resolves to {sleep_path!r}, expected '/clocks/sleep-clk'")

    av1ecc = props.get(AV1ECC_PATH)
    if av1ecc is None:
        errs.append(f"missing {AV1ECC_PATH} (av1ecc)")
    else:
        acompat = _check_prop_strlist(av1ecc, "compatible", AV1ECC_PATH, errs)
        if acompat is not None and acompat != ["qcom,glymur-av1ecc"]:
            errs.append(f"{AV1ECC_PATH}: expected compatible ['qcom,glymur-av1ecc'], got {acompat}")
        areg = _read_u32s(av1ecc, "reg", AV1ECC_PATH, errs)
        if areg is not None and areg != (0, 0x15220000, 0, 0x14000):
            errs.append(f"{AV1ECC_PATH}: unexpected reg {areg}")
        for prop, expected in (("#clock-cells", 1), ("#reset-cells", 1), ("#power-domain-cells", 1)):
            val = _read_u32(av1ecc, prop, AV1ECC_PATH, errs)
            if val is not None and val != expected:
                errs.append(f"{AV1ECC_PATH}: expected {prop} = <{expected}>")
        summary["video_clocks"] = ["videocc", "av1ecc"]


def _check_remoteproc_cdsp(props, phandles, errs, summary):
    """Verify remoteproc_cdsp firmware-name, memory regions, and FastRPC compute-cb nodes."""
    cdsp = props.get(CDSP_PATH)
    if cdsp is None:
        errs.append(f"missing {CDSP_PATH} (remoteproc_cdsp)")
        return
    if not _is_enabled(cdsp):
        errs.append(f"{CDSP_PATH}: remoteproc_cdsp is disabled")

    compat = _check_prop_strlist(cdsp, "compatible", CDSP_PATH, errs)
    if compat is not None:
        for req in ("qcom,glymur-cdsp-pas", "qcom,sm8550-cdsp-pas"):
            if req not in compat:
                errs.append(f"{CDSP_PATH}: missing '{req}' in compatible {compat}")

    fw = _check_prop_strlist(cdsp, "firmware-name", CDSP_PATH, errs)
    if fw is not None:
        summary["cdsp_firmware_name"] = fw
        if fw != EXPECTED_CDSP_FW:
            errs.append(f"{CDSP_PATH}: expected firmware-name {EXPECTED_CDSP_FW}, got {fw}")

    apps_smmu_ph = None
    cells = _read_u32s(cdsp, "iommus", CDSP_PATH, errs)
    if cells is not None:
        if len(cells) != 3 or cells[1:] != (0x2400, 0x400):
            errs.append(f"{CDSP_PATH}: unexpected iommus {cells}")
        else:
            apps_smmu_ph = cells[0]
            smmu_path = phandles.get(apps_smmu_ph)
            smmu_node = props.get(smmu_path) if smmu_path else None
            if smmu_node is None or not _is_enabled(smmu_node):
                errs.append(f"{CDSP_PATH}: iommus phandle {apps_smmu_ph} is not an enabled SMMU")

    mem_regions = _read_u32s(cdsp, "memory-region", CDSP_PATH, errs)
    if mem_regions is not None and len(mem_regions) != 2:
        errs.append(f"{CDSP_PATH}: expected 2 memory-region phandles, got {len(mem_regions)}")
    elif mem_regions is not None:
        for ph in mem_regions:
            mem_path = phandles.get(ph)
            mem_node = props.get(mem_path) if mem_path else None
            if not mem_path or not mem_path.startswith("/reserved-memory/") or mem_node is None:
                errs.append(f"{CDSP_PATH}: invalid memory-region phandle {ph}")
            elif "no-map" not in mem_node or "reg" not in mem_node:
                errs.append(f"{mem_path}: expected no-map and reg on CDSP reserved-memory")

    glink = props.get(CDSP_GLINK_PATH)
    if glink is None:
        errs.append(f"missing {CDSP_GLINK_PATH}")
        return
    remote_pid = _read_u32(glink, "qcom,remote-pid", CDSP_GLINK_PATH, errs)
    if remote_pid is not None and remote_pid != 5:
        errs.append(f"{CDSP_GLINK_PATH}: expected qcom,remote-pid = <5>, got {remote_pid}")
    glink_label = _check_prop_strlist(glink, "label", CDSP_GLINK_PATH, errs)
    if glink_label is not None and glink_label != ["cdsp"]:
        errs.append(f"{CDSP_GLINK_PATH}: expected label ['cdsp'], got {glink_label}")

    fastrpc = props.get(CDSP_FASTRPC_PATH)
    if fastrpc is None:
        errs.append(f"missing {CDSP_FASTRPC_PATH}")
        return
    fr_compat = _check_prop_strlist(fastrpc, "compatible", CDSP_FASTRPC_PATH, errs)
    if fr_compat is not None:
        for req in ("qcom,glymur-fastrpc", "qcom,kaanapali-fastrpc"):
            if req not in fr_compat:
                errs.append(f"{CDSP_FASTRPC_PATH}: missing '{req}' in compatible {fr_compat}")
    chans = _check_prop_strlist(fastrpc, "qcom,glink-channels", CDSP_FASTRPC_PATH, errs)
    if chans is not None and chans != ["fastrpcglink-apps-dsp"]:
        errs.append(f"{CDSP_FASTRPC_PATH}: unexpected qcom,glink-channels {chans}")
    fr_label = _check_prop_strlist(fastrpc, "label", CDSP_FASTRPC_PATH, errs)
    if fr_label is not None and fr_label != ["cdsp"]:
        errs.append(f"{CDSP_FASTRPC_PATH}: expected label ['cdsp'], got {fr_label}")
    if fastrpc.get("#address-cells") != b"\x00\x00\x00\x01" or fastrpc.get("#size-cells") != b"\x00\x00\x00\x00":
        errs.append(f"{CDSP_FASTRPC_PATH}: expected #address-cells = <1>, #size-cells = <0>")

    children = dict(_direct_children(props, CDSP_FASTRPC_PATH))
    if "compute-cb@9" in children:
        errs.append(f"{CDSP_FASTRPC_PATH}: secure compute-cb@9 must not be present")
    expected_names = {f"compute-cb@{cb:x}" for cb in EXPECTED_CDSP_CBS}
    actual_names = set(children)
    if actual_names != expected_names:
        missing = sorted(expected_names - actual_names)
        extra = sorted(actual_names - expected_names)
        errs.append(f"{CDSP_FASTRPC_PATH}: compute-cb mismatch (missing={missing}, extra={extra})")

    verified_cbs = []
    for cb_id in EXPECTED_CDSP_CBS:
        name = f"compute-cb@{cb_id:x}"
        node = children.get(name)
        if node is None:
            continue
        cpath = f"{CDSP_FASTRPC_PATH}/{name}"
        cb_compat = _check_prop_strlist(node, "compatible", cpath, errs)
        if cb_compat is not None and cb_compat != ["qcom,fastrpc-compute-cb"]:
            errs.append(f"{cpath}: unexpected compatible {cb_compat}")
        cb_reg = _read_u32(node, "reg", cpath, errs)
        if cb_reg is not None and cb_reg != cb_id:
            errs.append(f"{cpath}: reg {cb_reg:#x} does not match unit address {cb_id:#x}")
        if "dma-coherent" not in node:
            errs.append(f"{cpath}: missing dma-coherent")
        iommus = _read_u32s(node, "iommus", cpath, errs)
        if iommus is not None and apps_smmu_ph is not None:
            expected_iommus = (
                apps_smmu_ph, 0x2400 | cb_id, 0x440,
                apps_smmu_ph, 0x1960 | cb_id, 0x0,
                apps_smmu_ph, 0x19C0 | cb_id, 0x0,
            )
            if iommus != expected_iommus:
                errs.append(f"{cpath}: compute-cb iommus mismatch {iommus} != {expected_iommus}")
        verified_cbs.append(cb_id)
    summary["cdsp_compute_cbs"] = verified_cbs


def collect_errors(props):
    """Run all Mahua GPU, GMU, SMMU, and CDSP FastRPC DT checks; return (errors, summary)."""
    errs = []
    summary = {}
    phandles = _phandle_index(props)
    _check_root(props, errs, summary)
    smmu_ph = _check_adreno_smmu(props, phandles, errs, summary)
    _check_gpu_and_gmu(props, phandles, smmu_ph, errs, summary)
    _check_video_clocks(props, phandles, errs, summary)
    _check_remoteproc_cdsp(props, phandles, errs, summary)
    return errs, summary


def audit(props):
    """Validate parsed DTB property dict; raise ValueError on any mismatch."""
    errs, summary = collect_errors(props)
    if errs:
        raise ValueError("; ".join(errs))
    return summary


def check_dtb(data):
    """Parse raw DTB bytes and validate Mahua GPU, GMU, SMMU, and CDSP FastRPC nodes."""
    return audit(nodes(data))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dtb", type=Path, help="Path to compiled Mahua .dtb file")
    ap.add_argument("--json", action="store_true", help="Emit JSON result")
    ap.add_argument("-q", "--quiet", action="store_true", help="Suppress stdout on success")
    args = ap.parse_args(argv)

    data = args.dtb.read_bytes()
    errs, summary = collect_errors(nodes(data))
    if args.json:
        print(json.dumps({"ok": not errs, "errors": errs, "summary": summary}, indent=2))
    elif errs:
        for err in errs:
            print(f"ERROR: {err}", file=sys.stderr)
    elif not args.quiet:
        lo, hi = summary["gpu_opp_hz_range"]
        print(
            f"PASS {args.dtb.name}: {summary['gpu_compatible'][0]} / "
            f"{summary['gmu_compatible'][0]}, {summary['gpu_opp_count']} GPU OPPs "
            f"({lo // 1000000}-{hi // 1000000} MHz), adreno_smmu ({summary['adreno_smmu_irqs']} IRQs), "
            f"CDSP firmware-name + {len(summary['cdsp_compute_cbs'])} compute-cb nodes"
        )
    return 1 if errs else 0


if __name__ == "__main__":
    raise SystemExit(main())
