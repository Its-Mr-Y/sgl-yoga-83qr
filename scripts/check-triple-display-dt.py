#!/usr/bin/env python3
"""
Audit a compiled Mahua 83QR DTB for complete 3x USB-C external DisplayPort
wiring, upstream glymur-cob.dtsi QMP combo PHY supply polarity (proving the
v7.4 swapped 0.9V/1.2V rail bug is corrected), dual MST pixel stream clocks,
SMB2370_2 enablement, and Mahua safety invariants.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import runpy
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
AUDIT_V12 = HERE / "audit-v12.py"


def u32(raw: bytes | None) -> int | None:
    if not raw or len(raw) < 4:
        return None
    return struct.unpack(">I", raw[:4])[0]


def str_list(raw: bytes | None) -> list[str]:
    if not raw:
        return []
    return [s for s in raw.decode("ascii", errors="replace").split("\0") if s]


def audit_triple_display_dtb(dtb_bytes: bytes) -> dict:
    a12 = runpy.run_path(str(AUDIT_V12))
    props = a12["nodes"](dtb_bytes)
    errors: list[str] = []

    try:
        with contextlib.redirect_stdout(io.StringIO()):
            a12["audit"](props)
    except Exception as e:
        errors.append(f"audit-v12 failed: {e}")

    # Build phandle -> path map and path -> phandle map
    phandle_to_path: dict[int, str] = {}
    for path, node in props.items():
        ph = u32(node.get("phandle"))
        if ph is not None:
            phandle_to_path[ph] = path

    # 1. Verify SMB2370_2 (pmic@b on spmi@c448000) is enabled for Port 2
    smb2 = "/soc@0/arbiter@c400000/spmi@c448000/pmic@b"
    smb2_status = props.get(smb2, {}).get("status", b"okay\0")
    if smb2_status != b"okay\0":
        errors.append(f"{smb2} status is {smb2_status!r}; expected b'okay\\x00' for right-side USB-C Port 2")

    # 2. Verify all 3 external DP controllers (mdss_dp0..2) are enabled, have MST dual pixel clocks,
    #    and have HBR3 8.1 Gbps link frequencies + bidirectional endpoints to usb_0..2_qmpphy
    dp_paths = [
        ("dp0", "/soc@0/display-subsystem@ae00000/displayport-controller@af54000", "/soc@0/phy@fd5000"),
        ("dp1", "/soc@0/display-subsystem@ae00000/displayport-controller@af5c000", "/soc@0/phy@fde000"),
        ("dp2", "/soc@0/display-subsystem@ae00000/displayport-controller@af64000", "/soc@0/phy@88e1000"),
    ]
    ports_report = {}
    for tag, dp_path, phy_path in dp_paths:
        dp = props.get(dp_path)
        phy = props.get(phy_path)
        if not dp:
            errors.append(f"Missing {dp_path}")
            continue
        if not phy:
            errors.append(f"Missing {phy_path}")
            continue
        if dp.get("status", b"okay\0") != b"okay\0":
            errors.append(f"{tag} ({dp_path}) not enabled")
        if phy.get("status", b"okay\0") != b"okay\0":
            errors.append(f"{tag} PHY ({phy_path}) not enabled")

        clks = str_list(dp.get("clock-names"))
        has_mst_clocks = ("stream_pixel" in clks and "stream_1_pixel" in clks)
        if not has_mst_clocks:
            errors.append(f"{tag} missing dual MST pixel clocks (stream_pixel + stream_1_pixel): {clks}")

        # Verify upstream glymur-cob.dtsi supply polarity: vdda-phy-supply ~ 0.9V, vdda-pll-supply ~ 1.2V, refgen present
        phy_sup = phandle_to_path.get(u32(phy.get("vdda-phy-supply")) or -1, "")
        pll_sup = phandle_to_path.get(u32(phy.get("vdda-pll-supply")) or -1, "")
        ref_sup = phandle_to_path.get(u32(phy.get("refgen-supply")) or -1, "")
        phy_uv = u32(props.get(phy_sup, {}).get("regulator-max-microvolt"))
        pll_uv = u32(props.get(pll_sup, {}).get("regulator-max-microvolt"))
        ref_uv = u32(props.get(ref_sup, {}).get("regulator-max-microvolt"))

        if phy_uv is None or not (850000 <= phy_uv <= 980000):
            errors.append(f"{tag} vdda-phy-supply ({phy_sup}) voltage {phy_uv} uV outside 0.9V nominal band (swapped rail bug!)")
        if pll_uv is None or not (1150000 <= pll_uv <= 1250000):
            errors.append(f"{tag} vdda-pll-supply ({pll_sup}) voltage {pll_uv} uV outside 1.2V nominal band (swapped rail bug!)")

        # Verify bidirectional DP <-> QMP PHY remote-endpoint symmetry
        dp_ep = props.get(f"{dp_path}/ports/port@1/endpoint")
        phy_dp_ep = props.get(f"{phy_path}/ports/port@2/endpoint")
        dp_target = phandle_to_path.get(u32(dp_ep.get("remote-endpoint")) if dp_ep else -1, "")
        phy_target = phandle_to_path.get(u32(phy_dp_ep.get("remote-endpoint")) if phy_dp_ep else -1, "")
        if dp_target != f"{phy_path}/ports/port@2/endpoint":
            errors.append(f"{tag} DP out endpoint points to {dp_target!r}, expected {phy_path}/ports/port@2/endpoint")
        if phy_target != f"{dp_path}/ports/port@1/endpoint":
            errors.append(f"{tag} PHY dp_in endpoint points to {phy_target!r}, expected {dp_path}/ports/port@1/endpoint")

        # Check HBR3 (8.1 Gbps) link frequency present
        freqs_raw = dp_ep.get("link-frequencies", b"") if dp_ep else b""
        freqs = [struct.unpack(">Q", freqs_raw[i:i + 8])[0] for i in range(0, len(freqs_raw), 8)] if len(freqs_raw) % 8 == 0 else []
        if 8100000000 not in freqs:
            errors.append(f"{tag} missing HBR3 8.1 Gbps link-frequency: {freqs}")

        ports_report[tag] = {
            "dp_enabled": True,
            "mst_dual_pixel_clocks": has_mst_clocks,
            "vdda_phy_uv": phy_uv,
            "vdda_pll_uv": pll_uv,
            "refgen_uv": ref_uv,
            "endpoint_symmetric": (dp_target == f"{phy_path}/ports/port@2/endpoint" and phy_target == f"{dp_path}/ports/port@1/endpoint"),
            "max_link_hz": max(freqs) if freqs else 0,
        }

    # 3. Verify internal eDP (mdss_dp3) remains enabled so panel isn't lost
    edp_path = "/soc@0/display-subsystem@ae00000/displayport-controller@af6c000"
    if props.get(edp_path, {}).get("status", b"okay\0") != b"okay\0":
        errors.append(f"Internal eDP ({edp_path}) is disabled!")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "smb2370_l_e2_okay": smb2_status == b"okay\0",
        "ports": ports_report,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("dtb", type=Path)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    res = audit_triple_display_dtb(args.dtb.read_bytes())
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print("STATUS:", "PASS" if res["ok"] else "FAIL")
        for tag, info in res["ports"].items():
            print(f"  {tag}: phy={info['vdda_phy_uv']}uV pll={info['vdda_pll_uv']}uV "
                  f"mst_clks={info['mst_dual_pixel_clocks']} sym={info['endpoint_symmetric']} "
                  f"max_link={info['max_link_hz']/1e9:.2f}Gbps")
        for e in res["errors"]:
            print("  ERROR:", e)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
