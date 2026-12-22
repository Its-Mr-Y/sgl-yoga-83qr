"""Check Wi-Fi ISO labels, guard failures and readback with small in-memory payloads."""
import gzip
import io
from pathlib import Path
import runpy
import struct
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
iso = runpy.run_path(str(SCRIPTS / "make-v12-iso.py"))
kernel = runpy.run_path(str(HERE / "test_wifi_kernel.py"))
append = runpy.run_path(str(SCRIPTS / "installer-archive.py"))["append"]
sha = iso["sha"]
BOARD = iso["WIFI_BOARD"]
HOST = "/soc@0/pcie@1bf0000"
NM = "live-root/usr/bin/nmcli"
TOOL = "live-root/usr/bin/sgl-wifi"


def initrd(changes=None, no_exec=None):
    files = {"init": iso["WIFI_INIT"].read_bytes(), NM: b"nmcli", TOOL: b"sgl-wifi",
             BOARD: b"board data", "live-root/" + BOARD: b"board data"}
    files.update(changes or {})
    stream, records = io.BytesIO(), {}
    for name, data in files.items():
        if data is not None:
            append(stream, records, name, 0o100644 if name == no_exec else 0o100755, data)
    append(stream, records, "TRAILER!!!", 0, b"")
    return gzip.compress(stream.getvalue(), mtime=0)


def manifest(files):
    files["SHA256.TXT"] = "".join(f"{sha(files[n])}  {n}\n" for n in iso["media"]["NAMES"]).encode()


class WifiProfile(unittest.TestCase):
    def setUp(self):
        self.files = {"EFI/BOOT/BOOTAA64.EFI": b"loader", "YOGA.DTB": b"board",
                      "SGL.EFI": kernel["image"](kernel["CONFIG"]), "INITRD.GZ": initrd()}
        manifest(self.files)
        self.nodes = {
            HOST: {"linux,pci-domain": struct.pack(">I", 4), "status": b"okay\0"},
            HOST + "/pcie@0/wifi@0": {"compatible": b"pci17cb,1107\0"},
            "/soc@0/phy@1bf6000": {"status": b"okay\0"},
            "/soc@0/pcie@1b40000": {"linux,pci-domain": struct.pack(">I", 5), "status": b"disabled\0"},
        }
        # The GPT, El Torito catalog, ISO directories, newc and kernel gates are real.
        # Supply the synthetic FAT contents and decoded board without a Linux host.
        for target, overrides in [
            (iso["check_wifi"].__globals__, dict(WIFI_LOADER_SHA=sha(b"loader"), WIFI_DTB_SHA=sha(b"board"))),
            (iso["audit"], dict(nodes=lambda _: self.nodes, audit=lambda _: None)),
            (iso["v1"], dict(fat_reader=lambda *_: self.files.__getitem__)),
        ]:
            scoped = patch.dict(target, overrides)
            scoped.start()
            self.addCleanup(scoped.stop)
        self.raw = bytes(iso["OFFSET"] + 8192)

    def test_hybrid_readback_and_profile(self):
        disk = iso["build"](self.raw, "wifi")
        self.assertEqual(iso["verify"](bytes(disk), self.raw, "wifi"), sha(disk))
        pvd = disk[16 * 2048:17 * 2048]
        self.assertEqual(pvd[40:72].rstrip(), b"SGL_WIFI_16")
        self.assertIn(b"WIFI LIVE TRIAL", pvd[574:702])
        self.assertIn(b"No installer", iso["read_iso"](disk)["README.TXT"])
        with self.assertRaises(ValueError):
            iso["verify"](disk, self.raw, "candidate")
        self.nodes["/soc@0/pcie@1b40000"]["status"] = b"okay\0"
        with self.assertRaisesRegex(ValueError, "PCIe4"):
            iso["verify"](disk, self.raw, "wifi")

    def test_reject_install_payload_or_incomplete_desktop(self):
        for changes in ({"install-mode": b"dual-yoga\n"}, {"payload/system.ext4": b"disk"},
                        {"live-root/boot-disk": b"install"}, {"init": b"other"},
                        {NM: None}, {TOOL: None}, {BOARD: None}, {"live-root/" + BOARD: None},
                        {BOARD: b"different"}, {BOARD: b"", "live-root/" + BOARD: b""}):
            with self.subTest(names=list(changes)), self.assertRaises(ValueError):
                iso["check_wifi_archive"](initrd(changes))
        with self.assertRaises(ValueError):
            iso["check_wifi_archive"](initrd(no_exec=NM))
        with self.assertRaises(ValueError):
            iso["check_wifi_archive"](b"bad gzip")

    def test_reject_relabelled_installer_even_with_matching_manifest(self):
        faults = {"EFI/BOOT/BOOTAA64.EFI": b"changed", "YOGA.DTB": b"ssd-only",
                  "SGL.EFI": kernel["image"](kernel["INSTALL"]),
                  "INITRD.GZ": initrd({"payload": b"disk"})}
        for name, body in faults.items():
            with self.subTest(name=name), patch.dict(self.files, {name: body}):
                manifest(self.files)
                with self.assertRaises(ValueError):
                    iso["build"](self.raw, "wifi")
        self.files["SHA256.TXT"] = b"stale"
        with self.assertRaisesRegex(ValueError, "manifest"):
            iso["build"](self.raw, "wifi")


if __name__ == "__main__":
    unittest.main()
