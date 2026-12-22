"""Build the Yoga 83QR Wi-Fi and local NVMe kernel and its two-port Mahua DTB."""
from hashlib import sha256
import os
from pathlib import Path
import runpy
import struct


HERE = Path(__file__).resolve().parent
parts = runpy.run_path(str(HERE / "wifi-components.py"))
wifi = parts["kernel"]
v1, CMD = wifi["v1"], wifi["CMD"]
WORK, SRC, check, run = (wifi[k] for k in ("WORK", "SRC", "check", "run"))
audit = runpy.run_path(str(HERE / "audit-v12.py"))
DTB_SHA = "d9cfa177335b50a9c8a3718dbdd555307b927a493815886e09dc07406d49df4f"
NVME_OFF = ("NVME_MULTIPATH", "NVME_FABRICS", "NVME_TARGET", "NVME_TCP", "NVME_FC", "NVME_RDMA")


def validate(config_text):
    """Require the installer policy and all Wi-Fi checks except the two NVMe bans."""
    wifi["install"]["validate"](config_text)
    nvme = {f"CONFIG_{key}=y" for key in wifi["NVME"]}
    wifi["validate"]("\n".join(s for s in config_text.splitlines() if s not in nvme))


def board(original: bytes) -> bytes:
    """Disable only PCIe6 and its WWAN PHY in the published v1.3 Mahua board."""
    base = runpy.run_path(str(HERE / "ssd-only.py"))
    check(sha256(original).hexdigest() == base["ORIGINAL"], "Expected the v1.3 Mahua DTB")
    offsets = {}
    expected = audit["nodes"](original, offsets)
    radio, radio_phy, wwan, wwan_phy = base["RADIOS"]
    ssd, ssd_phy = base["SSD"], base["PHY"]
    tree = bytearray(original)
    # The padded FDT status value grows from eight to twelve bytes per property.
    for pos in sorted((offsets[p, "status"] for p in (wwan, wwan_phy)), reverse=True):
        check(tree[pos:pos+8] == b"okay\0\0\0\0", "Unexpected WWAN status")
        struct.pack_into(">I", tree, pos - 8, 9)
        tree[pos:pos+8] = b"disabled\0\0\0\0"
    for field in (4, 12, 36):
        size, = struct.unpack_from(">I", original, field)
        struct.pack_into(">I", tree, field, size + len(tree) - len(original))
    for path in (wwan, wwan_phy):
        expected[path]["status"] = b"disabled\0"
    result = bytes(tree)
    nodes = audit["nodes"](result)
    check(nodes == expected and sha256(result).hexdigest() == DTB_SHA, "Unexpected Mahua changes")
    audit["audit"](nodes)
    active = {path for path, node in nodes.items() if "linux,pci-domain" in node
              and node.get("status", b"okay\0") in (b"okay\0", b"ok\0")}
    check(active == {radio, ssd}, "Expected only Wi-Fi and SSD PCIe ports")
    for host, phy, domain in ((radio, radio_phy, 4), (ssd, ssd_phy, 5)):
        check(nodes[host]["linux,pci-domain"] == struct.pack(">I", domain)
              and nodes[host]["iommu-map"][4:8] == nodes["/soc@0/iommu@15480000"]["phandle"]
              and nodes[host + "/pcie@0"]["phys"] == nodes[phy]["phandle"]
              and nodes[phy]["status"] == b"okay\0", f"Invalid PCIe{domain} path")
    check(nodes[ssd]["vddpe-3v3-supply"] == nodes["/regulator-nvme"]["phandle"], "Invalid NVMe rail")
    card = nodes[radio + "/pcie@0/wifi@0"]
    supplies = {value for name, value in card.items() if name.endswith("-supply")}
    ldos = {node["phandle"] for name, node in nodes.items()
            if name.startswith("/wcn7850-pmu/regulators/ldo") and "phandle" in node}
    check(card["compatible"] == b"pci17cb,1107\0" and len(supplies) == 9 and supplies == ldos,
          "Invalid WCN7850 power path")
    return result


def check_image(kernel, config):
    audit["media"]["v1"]["check_linux"](kernel)
    check((CMD + "\0").encode("utf-16le") in kernel, "Unexpected EFI command line")
    check(wifi["embedded_config"](kernel) == config, "Image and kernel config disagree")


def baseline(directory):
    verified, record = parts["read"](desktop=False)
    check(directory == verified, "Expected the verified Wi-Fi component directory")
    data, kernel = (directory.joinpath(name).read_bytes() for name in ("wifi.config", "Image"))
    for name, body in (("wifi.config", data), ("Image", kernel)):
        check(sha256(body).hexdigest() == record["sha256"][name], f"Wi-Fi input changed: {name}")
    wifi["validate"](data.decode())
    check_image(kernel, data)
    return data


def build(stage: Path, wifi_components: Path) -> Path:
    """Use a separate object tree and leave the live trial kernel intact."""
    stage = Path(stage)
    check(stage.is_dir() and not stage.is_symlink(), "Expected a private staging directory")
    image, saved = stage / "Image", stage / "full.config"
    check(not any(os.path.lexists(p) for p in (image, saved)), "Full kernel output already exists")
    data = baseline(Path(wifi_components))
    check((WORK / "linux-7.4.tar.xz").is_file() and SRC.is_dir(), "Missing cached v1 source")
    v1["source"]()
    obj = WORK / "full-yoga-kernel"
    obj.mkdir(exist_ok=True)
    config = obj / ".config"
    check(not obj.is_symlink() and not config.is_symlink(), "Unexpected kernel build paths")
    config.write_bytes(data)
    run("bash", SRC / "scripts/config", "--file", config, "--enable", "BLK_DEV_NVME",
        *(word for key in NVME_OFF for word in ("--disable", key)))
    jobs = min(8, os.cpu_count() or 2)
    make = ["make", "-s", "-C", SRC, f"O={obj}", "ARCH=arm64", f"-j{jobs}"]
    run(*make, "olddefconfig")
    resolved = config.read_bytes()
    validate(resolved.decode())
    run(*make, "Image")
    check(config.read_bytes() == resolved, "Kernel config changed during compilation")
    kernel = (obj / "arch/arm64/boot/Image").read_bytes()
    check_image(kernel, resolved)
    with saved.open("xb") as stream:
        stream.write(resolved)
    with image.open("xb") as stream:
        stream.write(kernel)
    return image
