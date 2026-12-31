#!/usr/bin/env python3
"""Verify Mahua DTB USB-C connector endpoints and SMB2370 PMIC enablement."""

from pathlib import Path
import runpy
import struct
import sys

audit = runpy.run_path(str(Path(__file__).resolve().with_name("audit-v12.py")))
nodes = audit["nodes"]
require = audit["require"]

PORTS = (
    (0, "/soc@0/usb@a600000", "/soc@0/phy@fd5000", "usb_0", "usb_0_qmpphy"),
    (1, "/soc@0/usb@a800000", "/soc@0/phy@fde000", "usb_1", "usb_1_qmpphy"),
    (2, "/soc@0/usb@a000000", "/soc@0/phy@88e1000", "usb_2", "usb_2_qmpphy"),
)

SMB2370_PMICS = (
    ("smb2370_j_e2", "/soc@0/arbiter@c400000/spmi@c448000/pmic@9"),
    ("smb2370_k_e2", "/soc@0/arbiter@c400000/spmi@c448000/pmic@a"),
    ("smb2370_l_e2", "/soc@0/arbiter@c400000/spmi@c448000/pmic@b"),
)


def is_enabled(node):
    """Return True when a DT node's status property is absent or 'okay'/'ok'."""
    return node.get("status", b"okay\0") in (b"okay\0", b"ok\0")


def phandle_u32(props, path, prop):
    """Read and validate a big-endian 32-bit phandle property from a parsed node."""
    require(path in props, f"missing node {path}")
    raw = props[path].get(prop)
    require(raw is not None and len(raw) == 4, f"missing or invalid {prop} at {path}")
    val, = struct.unpack(">I", raw)
    require(val > 0, f"zero {prop} at {path}")
    return val


def check_symmetric(props, path_a, path_b, label_a, label_b):
    """Verify two OF graph endpoint nodes reference each other symmetrically."""
    ph_a = phandle_u32(props, path_a, "phandle")
    rem_a = phandle_u32(props, path_a, "remote-endpoint")
    ph_b = phandle_u32(props, path_b, "phandle")
    rem_b = phandle_u32(props, path_b, "remote-endpoint")
    require(ph_a != ph_b, f"duplicate phandle {ph_a} on {label_a} and {label_b}")
    require(rem_a == ph_b, f"{label_a} remote-endpoint ({rem_a}) != {label_b} phandle ({ph_b})")
    require(rem_b == ph_a, f"{label_b} remote-endpoint ({rem_b}) != {label_a} phandle ({ph_a})")


def verify(props):
    """Verify Mahua USB-C connector OF graph symmetry and SMB2370 enablement."""
    require("/" in props and props["/"].get("compatible") == b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0",
            "expected compiled Mahua DTB")
    require("/pmic-glink" in props and is_enabled(props["/pmic-glink"]),
            "/pmic-glink missing or disabled")

    for idx, usb_path, phy_path, usb_label, phy_label in PORTS:
        conn_path = f"/pmic-glink/connector@{idx}"
        require(conn_path in props, f"missing {conn_path}")
        require(props[conn_path].get("compatible") == b"usb-c-connector\0",
                f"unexpected compatible on {conn_path}")
        require(usb_path in props and is_enabled(props[usb_path]),
                f"{usb_label} ({usb_path}) missing or disabled")
        require(phy_path in props and is_enabled(props[phy_path]),
                f"{phy_label} ({phy_path}) missing or disabled")

        check_symmetric(
            props,
            f"{conn_path}/ports/port@0/endpoint",
            f"{usb_path}/ports/port@0/endpoint",
            f"connector@{idx}/port@0",
            f"{usb_label}_dwc3_hs",
        )
        check_symmetric(
            props,
            f"{conn_path}/ports/port@1/endpoint",
            f"{phy_path}/ports/port@0/endpoint",
            f"connector@{idx}/port@1",
            f"{phy_label}_out",
        )

    for label, pmic_path in SMB2370_PMICS:
        require(pmic_path in props, f"missing {label} ({pmic_path})")
        require(is_enabled(props[pmic_path]), f"{label} ({pmic_path}) is not enabled")
        repeater_path = f"{pmic_path}/phy@fd00"
        require(repeater_path in props and is_enabled(props[repeater_path]),
                f"{label}_eusb2_repeater ({repeater_path}) missing or disabled")

    print("Mahua USB-C graph verified: connector@0..2 <-> usb_0..2_dwc3_hs / usb_0..2_qmpphy_out, smb2370_j/k/l_e2 enabled.")


def main(dtb_path):
    """Parse a compiled Mahua DTB and run structural and USB-C graph checks."""
    props = nodes(dtb_path.read_bytes())
    audit["audit"](props)
    verify(props)


if __name__ == "__main__":
    require(len(sys.argv) == 2, f"usage: {Path(sys.argv[0]).name} <mahua.dtb>")
    main(Path(sys.argv[1]))
