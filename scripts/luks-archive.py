"""Check the encrypted installer and the exact early unlock program on each boot path."""
import io
import re
from pathlib import Path
import runpy
import stat

HERE = Path(__file__).resolve().parent
parts = runpy.run_path(str(HERE / "luks-components.py"))
kernel = runpy.run_path(str(HERE / "luks-kernel.py"))
root = runpy.run_path(str(HERE / "full-root.py"))
arc, check, sha = root["arc"], root["check"], root["sha"]
SHARED = ("stop", "board", "match_node", "idle", "select_disk", "verify_payload", "radio_status",
          "authorize", "partition", "check_partitions", "configure_display", "verify_wifi",
          "vm_graphics_check", "set_password", "configure_account")
PAYLOAD = ("BOOTAA64.EFI", "SGL.EFI", "YOGA.DTB", "INITRD.GZ", "system.ext4")
MARKER = "sgl-luks-v18"
ROOT_GUID = "B921B045-1DF0-41C3-AF44-4C6F280D3FAE"
LUKS_GUID = "CA7D7CCB-63ED-4C53-861C-1742536059CC"


def compose():
    """Reuse v1.7 identity checks. Do not ship its plaintext install path."""
    src = (HERE / "installer-init").read_text()
    template = (HERE / "luks-installer").read_text()
    common = []
    for name in SHARED:
        matches = re.findall(r"^" + name + r"\(\) \{.*?^\}", src, flags=re.M | re.S)
        check(len(matches) == 1, f"Missing or repeated installer guard {name}")
        common.append(matches[0])
    # The ESP remains unencrypted. Only copy the verified boot files.
    esp = src[src.index('    echo "Installing the ARM64 fallback boot files."'):]
    esp = esp[:esp.index("\n}")]
    check("mkfs.vfat" in esp and "system.ext4" not in esp, "Unexpected ESP writer")
    common.append("install_esp() {\n" + esp + "\n}")
    body = "\n\n".join(common)
    check(body.count(ROOT_GUID) == 1 and template.count("# INSERT SHARED FUNCTIONS") == 1,
          "Unexpected installer layout")
    text = template.replace("# INSERT SHARED FUNCTIONS", body.replace(ROOT_GUID, LUKS_GUID))
    check("install_system()" not in text and "target=/dev/$rootpart" not in text and
          text.count("dd if=/payload/system.ext4") == 1, "Unexpected plaintext writer")
    return text.encode("ascii")


def boot_archive(data, installed):
    records = arc["scan"](io.BytesIO(data))
    check(records.get(MARKER, (None, None))[1] == sha(b"luks-v18\n"), "Missing LUKS profile")
    check(not any(k in ("sgl-full-v17", "boot-disk", "live-root") or k.startswith("live-root/")
                  for k in records), "Mixed installer profiles")
    init = (HERE / "luks-disk-init").read_bytes() if installed else compose()
    check(records["init"][1] == sha(init), "Unexpected early boot program")
    for name in ("init", "usr/sbin/cryptsetup", "usr/sbin/dmsetup"):
        header = records[name][0]
        mode = int(header[14:22], 16)
        check(stat.S_ISREG(mode) and mode & 0o111 and int(header[54:62], 16), f"Invalid {name}")
    for name in root["REGDB"] | root["RADIO"]:
        check(name in records and int(records[name][0][54:62], 16) > 0, "Missing early firmware")
    if installed:
        check(not any(k.startswith(("payload/", "install-mode", "fs-block-size"))
                      or k == "payload" for k in records), "Installer content in installed boot")
    return records


def check_media(files):
    ordered = ("EFI/BOOT/BOOTAA64.EFI", "SGL.EFI", "YOGA.DTB", "INITRD.GZ")
    manifest = "".join(f"{sha(files[name])}  {name}\n" for name in ordered).encode()
    check(files["SHA256.TXT"] == manifest, "Bad LUKS media manifest")
    for name in ("EFI/BOOT/BOOTAA64.EFI", "YOGA.DTB"):
        check(sha(files[name]) == parts["V17"]["sha256"][name.split("/")[-1]], "Wrong boot hardware")
    linux = files["SGL.EFI"]
    config = kernel["embedded_config"](linux)
    kernel["validate"](config.decode())
    kernel["check_image"](linux, config)
    data = files["INITRD.GZ"]
    entries = boot_archive(data, False)
    check(entries["install-mode"][1] == sha(b"yoga\n") and
          entries["fs-block-size"][1] == sha(b"4096\n"), "Expected manual encrypted installer")
    check({n[8:] for n in entries if n.startswith("payload/")} == set(PAYLOAD) | {"SHA256.TXT"},
          "Unexpected installer payload")
    for name in ordered[:-1]:
        check(entries["payload/" + name.split("/")[-1]][1] == sha(files[name]), "Wrong ESP payload")
    expected = "".join(f"{entries['payload/' + k][1]}  {k}\n" for k in PAYLOAD).encode()
    check(entries["payload/SHA256.TXT"][1] == sha(expected), "Bad install manifest")
    nested = root["read"](data, {"payload/INITRD.GZ"})["payload/INITRD.GZ"]
    disk = boot_archive(nested, True)
    for name in root["REGDB"] | root["RADIO"] | {"usr/sbin/cryptsetup", "usr/sbin/dmsetup"}:
        check(entries[name][1] == disk[name][1], f"Mismatched early boot tool {name}")
