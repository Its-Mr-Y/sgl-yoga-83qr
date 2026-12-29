#!/usr/bin/env python3
"""Compile and audit the upstream-synced 83QR Mahua device tree and overlay.

Compiles hardware/mahua-lenovo-yoga-slim7x-gen11.dts (and optionally applies
hardware/overlays/yoga-83qr-upstream-sync.dtso via fdtoverlay), then verifies:
- Pinned v7.4 reference DTS SHA-256 invariance
- EC node @70 on i2c9 (lenovo,yoga-slim7x-gen11-ec)
- smb2370_l_e2 status == "okay"
- Mahua GPU/GMU compatibles (qcom,adreno-44060000 / qcom,adreno-gmu-x285.0)
- 12-core (2 x 6) Mahua CPU topology and absence of cluster 2 phantom PMICs
- TLMM GPIO 65 EC reset reservation (<4 4>, <10 2>, <44 4>, <65 1>)
- Zero dual-enabled shared addresses via audit-v12.py
"""
import argparse
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BOARD_SHA = "daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c"
REF_DTS = ROOT / "hardware/glymur-lenovo-yoga-slim7x.dts"
DEFAULT_DTS = ROOT / "hardware/mahua-lenovo-yoga-slim7x-gen11.dts"
DEFAULT_OVERLAY = ROOT / "hardware/overlays/yoga-83qr-upstream-sync.dtso"

BOARD = "lenovo,yoga-slim7x-gen11"
SOC = "qcom,mahua"
EC_COMPAT = ["lenovo,yoga-slim7x-gen11-ec"]
GPU_COMPAT = ["qcom,adreno-44060000", "qcom,adreno"]
GMU_COMPAT = ["qcom,adreno-gmu-x285.0", "qcom,adreno-gmu"]
EXPECTED_GPIO_RESERVED = [4, 4, 10, 2, 44, 4, 65, 1]

FALLBACK_PATHS = {
    "i2c9": "/soc@0/geniqup@ac0000/i2c@a84000",
    "gpu": "/soc@0/gpu@3d00000",
    "gmu": "/soc@0/gmu@3d6c000",
    "smb2370_l_e2": "/soc@0/arbiter@c400000/spmi@c448000/pmic@b",
    "tlmm": "/soc@0/pinctrl@f100000",
    "spmi0": "/soc@0/arbiter@c400000/spmi@c426000",
}


def check(ok, why):
    if not ok:
        raise ValueError(why)


def sha256_file(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_pinned_reference():
    check(REF_DTS.is_file(), f"Missing pinned v7.4 board source: {REF_DTS}")
    digest = sha256_file(REF_DTS)
    check(digest == BOARD_SHA,
          f"Pinned v7.4 board source modified ({digest} != {BOARD_SHA})")


def swarm_root():
    """Return the grandparent directory when present (for sgl-swarm checkouts)."""
    return ROOT.parents[1] if len(ROOT.parents) > 1 else None


def build_tool_env():
    """Return environment with optional swarm tools/root appended if present."""
    env = os.environ.copy()
    parent = swarm_root()
    tools_root = (parent / "tools/root") if parent is not None else None
    if tools_root is not None and tools_root.is_dir():
        extra_bin = f"{tools_root}/usr/bin:{tools_root}/bin"
        env["PATH"] = f"{env.get('PATH', '')}:{extra_bin}" if env.get("PATH") else extra_bin
        extra_ld = f"{tools_root}/usr/lib/x86_64-linux-gnu:{tools_root}/usr/lib"
        ld = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = f"{ld}:{extra_ld}" if ld else extra_ld
    return env


def find_tool(names, env, explicit=None):
    if explicit is not None:
        p = Path(explicit)
        check(p.is_file(), f"Missing required tool: {p}")
        return str(p)
    path = env.get("PATH", "")
    for name in names:
        found = shutil.which(name, path=path)
        if found:
            return found
    raise ValueError(f"Missing required tool (tried {', '.join(names)})")


def resolve_linux_src(explicit=None):
    """Locate a Linux tree providing arch/arm64/boot/dts/qcom and include."""
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    if os.environ.get("SGL_LINUX_SRC"):
        candidates.append(Path(os.environ["SGL_LINUX_SRC"]))
    work_dir = Path(os.environ.get("SGL_WORK_DIR", ROOT / "work"))
    candidates.append(work_dir / "linux-7.4")
    parent = swarm_root()
    if parent is not None:
        candidates.append(parent / "upstream-ref/v7.4")

    for cand in candidates:
        qcom = cand / "arch/arm64/boot/dts/qcom"
        if (qcom / "mahua.dtsi").is_file() and (cand / "include").is_dir():
            return cand.resolve()
    raise ValueError(
        "Unable to locate Linux v7.4 DTS headers (mahua.dtsi). "
        "Pass --linux-src PATH or set SGL_LINUX_SRC / SGL_WORK_DIR."
    )


def preprocess_and_compile(source, out_path, src, dtc_bin, cpp_bin, env, is_overlay=False):
    qcom = src / "arch/arm64/boot/dts/qcom"
    inc_dirs = [source.parent, ROOT / "hardware", qcom]
    prefixes = src / "scripts/dtc/include-prefixes"
    if prefixes.is_dir():
        inc_dirs.append(prefixes)
    inc_dirs.append(src / "include")

    pp = out_path.with_suffix(".pp")
    cpp_cmd = [cpp_bin]
    if Path(cpp_bin).name.startswith("gcc"):
        cpp_cmd.append("-E")
    cpp_cmd += ["-nostdinc"]
    for d in inc_dirs:
        cpp_cmd += ["-I", str(d)]
    cpp_cmd += ["-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(source), "-o", str(pp)]
    sp.run(cpp_cmd, env=env, check=True)

    dtc_cmd = [
        dtc_bin, "-I", "dts", "-O", "dtb", "-@",
        "-i", str(qcom), "-i", str(ROOT / "hardware"), "-i", str(source.parent),
    ]
    if not is_overlay:
        dtc_cmd += ["-b", "0"]
    dtc_cmd += ["-o", str(out_path), str(pp)]
    res = sp.run(dtc_cmd, env=env, capture_output=True, text=True)
    if res.returncode != 0:
        raise ValueError(f"dtc failed for {source.name}: {res.stderr.strip()}")


def fdtget_tokens(fdtget_bin, dtb, env, *args):
    return sp.check_output([fdtget_bin, *args], env=env, text=True).split()


def resolve_node(fdtget_bin, dtb, env, symbol):
    try:
        return sp.check_output(
            [fdtget_bin, "-t", "s", str(dtb), "/__symbols__", symbol],
            env=env, stderr=sp.DEVNULL, text=True,
        ).strip()
    except sp.CalledProcessError:
        return FALLBACK_PATHS[symbol]


def audit(dtb, env=None, fdtget_bin=None):
    """Verify Mahua upstream DT invariants using fdtget and audit-v12.py."""
    dtb = Path(dtb)
    check(dtb.is_file(), f"Missing DTB: {dtb}")
    env = env or build_tool_env()
    fdtget_bin = fdtget_bin or find_tool(("fdtget",), env)

    def get(*args):
        return fdtget_tokens(fdtget_bin, dtb, env, *args)

    def children(node_path):
        return set(get("-l", str(dtb), node_path))

    # 1. Board / SoC compatible
    compat = get("-t", "s", str(dtb), "/", "compatible")
    check(compat == [BOARD, SOC], f"Unexpected root compatible: {compat}")

    # 2. 12-core (2 x 6) Mahua CPU topology & absence of cluster 2 phantom PMICs
    cpus = {n for n in children("/cpus") if n.startswith("cpu@")}
    expected_cpus = {f"cpu@{(c << 16) + (i << 8):x}" for c in range(2) for i in range(6)}
    check(cpus == expected_cpus, f"Expected 12 CPU nodes, got {sorted(cpus)}")
    check(children("/cpus/cpu-map") == {"cluster0", "cluster1"}, "Wrong CPU map clusters")
    for cluster in range(2):
        check(children(f"/cpus/cpu-map/cluster{cluster}") == {f"core{i}" for i in range(6)},
              f"Expected 6 cores in cluster{cluster}")
    pmics = children(FALLBACK_PATHS["spmi0"])
    check(not pmics.intersection({"pmic@3", "pmic@8", "pmic@9"}),
          f"Unexpected cluster 2 PMIC present: {sorted(pmics)}")
    check("pmic@2" in pmics, "Shared PMIC pmic@2 missing")

    # 3. TLMM GPIO 65 EC reset reservation
    tlmm_path = resolve_node(fdtget_bin, dtb, env, "tlmm")
    gpio_res = [int(x) for x in get("-t", "u", str(dtb), tlmm_path, "gpio-reserved-ranges")]
    check(gpio_res == EXPECTED_GPIO_RESERVED, f"Unexpected gpio-reserved-ranges: {gpio_res}")

    # 4. EC node @70 on i2c9
    i2c9_path = resolve_node(fdtget_bin, dtb, env, "i2c9")
    alias_i2c9 = get("-t", "s", str(dtb), "/aliases", "i2c9")
    check(alias_i2c9 == [i2c9_path], f"i2c9 alias mismatch: {alias_i2c9} != [{i2c9_path}]")
    check(get("-t", "s", str(dtb), i2c9_path, "status") == ["okay"],
          f"Expected {i2c9_path} status okay")
    check("embedded-controller@70" in children(i2c9_path),
          f"Missing embedded-controller@70 under {i2c9_path}")
    ec_path = f"{i2c9_path}/embedded-controller@70"
    ec_compat = get("-t", "s", str(dtb), ec_path, "compatible")
    check(ec_compat == EC_COMPAT, f"Unexpected EC compatible: {ec_compat}")
    ec_reg = [int(x, 0) for x in get("-t", "u", str(dtb), ec_path, "reg")]
    check(ec_reg == [0x70], f"Unexpected EC reg: {ec_reg}")

    # 5. smb2370_l_e2 status okay
    smb_path = resolve_node(fdtget_bin, dtb, env, "smb2370_l_e2")
    smb_status = get("-t", "s", str(dtb), smb_path, "status")
    check(smb_status == ["okay"], f"Expected smb2370_l_e2 status okay, got {smb_status}")

    # 6. Mahua GPU & GMU compatibles
    gpu_path = resolve_node(fdtget_bin, dtb, env, "gpu")
    gmu_path = resolve_node(fdtget_bin, dtb, env, "gmu")
    gpu_compat = get("-t", "s", str(dtb), gpu_path, "compatible")
    gmu_compat = get("-t", "s", str(dtb), gmu_path, "compatible")
    check(gpu_compat == GPU_COMPAT, f"Unexpected GPU compatible: {gpu_compat}")
    check(gmu_compat == GMU_COMPAT, f"Unexpected GMU compatible: {gmu_compat}")

    # 7. Full structural & zero dual-enabled shared-address audit via audit-v12.py
    audit_v12 = runpy.run_path(str(Path(__file__).with_name("audit-v12.py")))
    props = audit_v12["nodes"](dtb.read_bytes())
    audit_v12["audit"](props)
    print(
        f"83QR Mahua upstream DT checked ({dtb.name}): "
        "EC @70 on i2c9, smb2370_l_e2 okay, GPU/GMU Mahua compatibles, 12 CPUs, GPIO 65 reserved"
    )


def build_dtb(
    stage,
    dts=DEFAULT_DTS,
    overlay=None,
    base_v74=False,
    linux_src=None,
    dtc=None,
    out_dtb=None,
):
    """Compile the Mahua upstream DTS (and optional overlay), then audit the DTB."""
    verify_pinned_reference()
    stage = Path(stage)
    stage.mkdir(parents=True, exist_ok=True)
    env = build_tool_env()
    src = resolve_linux_src(linux_src)
    cpp_bin = find_tool(("cpp-13", "cpp", "gcc"), env)
    dtc_bin = find_tool(("dtc",), env, explicit=dtc)
    fdtget_bin = find_tool(("fdtget",), env)

    if base_v74:
        mahua_mod = runpy.run_path(str(Path(__file__).with_name("mahua.py")))
        dts_path = stage / "mahua-v74-base.dts"
        dts_path.write_text(mahua_mod["adapt"](REF_DTS.read_text()))
        if overlay is None:
            overlay = DEFAULT_OVERLAY
    else:
        dts_path = Path(dts)
        check(dts_path.is_file(), f"Missing DTS: {dts_path}")

    base_dtb = stage / "base.dtb"
    preprocess_and_compile(dts_path, base_dtb, src, dtc_bin, cpp_bin, env, is_overlay=False)
    final_dtb = base_dtb

    if overlay is not None:
        ov_path = Path(overlay)
        check(ov_path.is_file(), f"Missing overlay DTSO: {ov_path}")
        fdtoverlay_bin = find_tool(("fdtoverlay",), env)
        dtbo = stage / (ov_path.stem + ".dtbo")
        preprocess_and_compile(ov_path, dtbo, src, dtc_bin, cpp_bin, env, is_overlay=True)
        merged_dtb = stage / "merged.dtb"
        sp.run([fdtoverlay_bin, "-i", str(base_dtb), "-o", str(merged_dtb), str(dtbo)],
               env=env, check=True)
        final_dtb = merged_dtb

    audit(final_dtb, env=env, fdtget_bin=fdtget_bin)
    if out_dtb is not None:
        out_dtb = Path(out_dtb)
        out_dtb.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(final_dtb, out_dtb)
        return out_dtb
    return final_dtb


def build(v1, stage, overlay=None):
    """Compatibility entry point matching scripts/mahua.py (v1 dict + stage Path)."""
    check(v1["sha"](v1["BOARD"]) == v1["BOARD_SHA"], "Wrong Yoga board source")
    return build_dtb(
        stage,
        linux_src=v1["SRC"],
        dtc=v1["OBJ"] / "scripts/dtc/dtc",
        overlay=overlay,
        out_dtb=Path(stage) / "mahua-lenovo-yoga-slim7x-gen11.dtb",
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dts", type=Path, default=DEFAULT_DTS,
                        help="Mahua upstream board DTS to compile")
    parser.add_argument("--overlay", nargs="?", const=DEFAULT_OVERLAY, default=None, type=Path,
                        help="Optional DTSO overlay to apply with fdtoverlay")
    parser.add_argument("--base-v74", action="store_true",
                        help="Use scripts/mahua.py v7.4 base instead of --dts (implies --overlay)")
    parser.add_argument("--linux-src", type=Path, default=None,
                        help="Path to Linux source tree with arch/arm64/boot/dts/qcom")
    parser.add_argument("--dtc", type=Path, default=None, help="Path to dtc binary")
    parser.add_argument("-o", "--output", type=Path, default=None,
                        help="Optional destination path for the compiled and audited DTB")
    parser.add_argument("--audit-only", type=Path, default=None,
                        help="Audit an existing compiled DTB without recompiling")
    args = parser.parse_args(argv)

    if args.audit_only is not None:
        verify_pinned_reference()
        audit(args.audit_only)
        return 0

    with tempfile.TemporaryDirectory(prefix="mahua_upstream_dt_") as tmp:
        build_dtb(
            Path(tmp),
            dts=args.dts,
            overlay=args.overlay,
            base_v74=args.base_v74,
            linux_src=args.linux_src,
            dtc=args.dtc,
            out_dtb=args.output,
        )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, sp.SubprocessError) as exc:
        sys.exit(f"Mahua upstream DT check stopped: {exc}")
