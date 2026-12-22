#!/usr/bin/env python3
"""Package the v1.6 WCN7850 live experiment from verified local build outputs."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import runpy
import struct
import sys
import tempfile

HERE = Path(__file__).resolve().parent
parts = runpy.run_path(str(HERE / "wifi-components.py"))
fw = runpy.run_path(str(HERE / "wifi-firmware.py"))
archive = runpy.run_path(str(HERE / "wifi-archive.py"))
base = archive["base"]
iso, audit, check, sha = (base[k] for k in ("iso", "audit", "check", "sha"))
OUT, run, file_sha = (parts[k] for k in ("OUT", "run", "sha"))
LABEL = "SGL-83QR-v1.6-Xfce-wifi-live"
OFF = (base["SSD"], base["PHY"], *base["RADIOS"][2:])


def wifi_tree(data):
    """Only disable SSD and WWAN with their PHYs. Preserve the actual Wi-Fi rails."""
    check(sha(data) == base["ORIGINAL"], "Expected original Mahua board")
    offsets = {}
    expected = audit["nodes"](data, offsets)
    tree = bytearray(data)
    for start in sorted((offsets[p, "status"] for p in OFF), reverse=True):
        check(tree[start:start+8] == b"okay\0\0\0\0", "Unexpected PCI status")
        struct.pack_into(">I", tree, start-8, 9)
        tree[start:start+8] = b"disabled\0\0\0\0"
    for off in (4, 12, 36):
        struct.pack_into(">I", tree, off, struct.unpack_from(">I", data, off)[0] + len(tree)-len(data))
    for path in OFF:
        expected[path]["status"] = b"disabled\0"
    result = bytes(tree)
    nodes = audit["nodes"](result)
    check(nodes == expected and sha(result) == iso["WIFI_DTB_SHA"], "Unexpected board changes")
    audit["audit"](nodes)
    host, phy = base["RADIOS"][:2]
    port = nodes[host + "/pcie@0"]
    radio = nodes[host + "/pcie@0/wifi@0"]
    supplies = {value for key, value in radio.items() if key.endswith("-supply")}
    ldos = {node["phandle"] for name, node in nodes.items()
            if name.startswith("/wcn7850-pmu/regulators/ldo") and "phandle" in node}
    check(port["phys"] == nodes[phy]["phandle"] and radio["compatible"] == b"pci17cb,1107\0"
          and len(supplies) == 9 and supplies == ldos, "Invalid WCN7850 power path")
    return result


def baseline():
    record = json.loads((HERE.parent / "docs/results/v13-build.json").read_text())["sha256"]
    inputs = (OUT / "installer-x77256zj/tools.cpio.gz", OUT / "v12/BOOTAA64.EFI",
              OUT / "v12/mahua-lenovo-yoga-slim7x.dtb")
    for path in inputs:
        check(not path.is_symlink() and path.is_file() and file_sha(path) == record[path.name],
              f"Missing or changed v1.3 input {path.name}")
    return inputs


def build(dest):
    revision = os.environ["SGL_SOURCE_COMMIT"]
    check(re.fullmatch("[a-f0-9]{40}", revision), "Missing source revision")
    components, record = parts["read"]()
    tools, loader, original = baseline()
    stage = Path(tempfile.mkdtemp(prefix="wifi-live-", dir=OUT))
    dtb, initrd = stage / "YOGA.DTB", stage / "INITRD.GZ"
    kernel = components / "Image"
    dtb.write_bytes(wifi_tree(original.read_bytes()))
    firmware = fw["fetch"](OUT.parent / "wifi-firmware")
    print("Packing SGL, early firmware and temporary Xfce session")
    count = archive["build"](tools, components / parts["TAR"], firmware, initrd)
    rehearsal = runpy.run_path(str(HERE / "test-wifi-vm.py"))["smoke"](initrd)
    image, optical = (stage / (LABEL + ext) for ext in (".img", ".iso"))
    print("Read back", count, "archive entries. Verifying both media layouts.")
    iso["media"]["build"]([loader, kernel, dtb, initrd], image, mahua=True)
    raw = image.read_bytes()
    disk = iso["build"](raw, "wifi")
    digest = iso["verify"](disk, raw, "wifi")
    check(base["save"](optical, disk) == digest, "ISO checksum mismatch")
    del disk, raw
    print("Checking virtual EFI handoff without host drives or networking")
    run(sys.executable, "-B", HERE / "test-efi-media.py", optical, image)
    hashes = {**record["sha256"], **{p.name: file_sha(p) for p in (dtb, loader, tools, initrd, image)}}
    hashes[optical.name] = digest
    report = dict(commit=revision, components_commit=record["commit"], sha256=hashes,
                  linux_firmware=fw["REVISION"], firmware_sha256={k: sha(v) for k, v in firmware.items()},
                  hardware="untested", rehearsal=rehearsal,
                  tests={"archive": "pass", "iso_fat": "pass", "efi_stub": "pass", "vm_desktop": "pass"},
                  finished_utc=datetime.now(timezone.utc).isoformat())
    output = dest / stage.name
    output.mkdir(exist_ok=False)
    check(base["save"](output / optical.name, optical.read_bytes()) == digest, "Bad export")
    with (output / "wifi-results.json").open("x", newline="\n") as out:
        out.write(json.dumps(report, indent=2) + "\n")
    print("PASS Wi-Fi trial ISO readback and virtual EFI. Radio and hardware untested.")
    print(output / optical.name, digest)


if __name__ == "__main__":
    check(sys.platform == "linux" and os.geteuid() != 0, "Run using scripts/wifi-wsl")
    build(Path(sys.argv[1]))
