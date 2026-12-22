"""Host-only tests for the RAM root, firmware paths and isolation checks."""
import gzip
import io
from pathlib import Path
import runpy
import tarfile
import tempfile
import unittest


HERE = Path(__file__).resolve().parents[1] / "scripts"
build = runpy.run_path(str(HERE / "build-wifi.py"))
wifi = build["archive"]
arc, live = wifi["arc"], wifi["live"]
board = build["iso"]["WIFI_BOARD"]


def tarball(path, items):
    with tarfile.open(path, "w:gz") as tar:
        for name, kind, data in items:
            row = tarfile.TarInfo("./" + name)
            row.type = kind
            row.mode = 0o755
            if row.isreg():
                row.size = len(data)
            elif row.issym() or row.islnk():
                row.linkname = data.decode()
            tar.addfile(row, io.BytesIO(data))


class WifiArchiveTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.tar = self.root / "test.tar.gz"

    def test_tar_fails_closed(self):
        for bad in [[("../outside", tarfile.REGTYPE, b"x")],
                    [("lib", tarfile.SYMTYPE, b"/tmp"), ("lib/a", tarfile.REGTYPE, b"x")],
                    [("a", tarfile.REGTYPE, b"1"), ("a", tarfile.REGTYPE, b"2")],
                    [("a", tarfile.LNKTYPE, b"../host")], [("a", tarfile.BLKTYPE, b"")],
                    [("a/b", tarfile.REGTYPE, b"x")]]:
            with self.subTest(items=bad), self.assertRaises(ValueError):
                tarball(self.tar, bad)
                wifi["desktop"](self.tar)

    def test_real_file_and_link(self):
        tarball(self.tar, [("etc", tarfile.DIRTYPE, b""), ("etc/a", tarfile.REGTYPE, b"one"),
                           ("etc/h", tarfile.LNKTYPE, b"./etc/a"), ("etc/s", tarfile.SYMTYPE, b"a")])
        tree = wifi["desktop"](self.tar)
        self.assertEqual(tree["etc/h"][3], b"one")
        self.assertEqual(wifi["resolve"](tree, "etc/s"), "etc/a")

    def test_wifi_only_archive(self):
        tools = self.root / "init.gz"
        with gzip.open(tools, "wb") as out:
            records = {}
            for name, mode, body in (("init", 0o100755, b"old"), ("usr", 0o40755, b""),
                                     ("usr/lib", 0o40755, b""), ("lib", 0o120777, b"usr/lib"),
                                     ("TRAILER!!!", 0, b"")):
                arc["append"](out, records, name, mode, body)
        items = {k: (tarfile.REGTYPE, b"program") for k in wifi["REQUIRED"]
                 if k not in (wifi["WANT"], "usr/bin/sgl-wifi")}
        items["etc/fstab"] = tarfile.REGTYPE, b"/dev/root / ext4 defaults 0 0\n# RAM\n"
        items[live["TTY1"]] = tarfile.SYMTYPE, b"/usr/lib/systemd/system/getty@.service"
        items[live["SHUTDOWN"]] = tarfile.SYMTYPE, b"/usr/lib/systemd/system/reboot.target"
        items[live["POWER_OFF"].decode()[1:]] = tarfile.REGTYPE, b"poweroff"
        items["lib"] = tarfile.SYMTYPE, b"usr/lib"
        for key in [*items, wifi["WANT"]]:
            for idx in range(1, len(key.split("/"))):
                items["/".join(key.split("/")[:idx])] = tarfile.DIRTYPE, b""
        tarball(self.tar, [(key, *data) for key, data in items.items()])
        output = self.root / "wifi.gz"
        count = wifi["build"](tools, self.tar, {board: b"stand-in"}, output)
        result = arc["scan"](output)
        self.assertEqual(len(result), count)
        self.assertNotIn("live-root/" + live["TTY1"], result)
        self.assertEqual(result["live-root/etc/fstab"][1], wifi["sha"](b"# RAM\n"))
        for name in wifi["REGDB"] | {board}:
            self.assertEqual(result[name][1], result["live-root/" + name][1])
        build["iso"]["check_wifi_archive"](output.read_bytes())

    def test_isolation_and_private_status(self):
        init = (HERE / "wifi-init").read_text()
        self.assertIn("/sys/block/* /sys/class/nvme/*", init)
        self.assertIn("0004:*)", init)
        self.assertIn("pcie@1b40000 pcie@1c00000", init)
        self.assertIn("WIFI-RAM-PASS", init)
        self.assertIn("ram_root && no_disks || fail recheck", init)
        for word in ("mkfs", "dd if=", "parted ", "payload/", "mount /dev/"):
            self.assertNotIn(word, init)
        status = (HERE / "sgl-wifi").read_text()
        self.assertIn("nmcli -f TYPE,STATE device status", status)
        for word in ("--show-secrets", "wifi list", "connection show", "dmesg", "scan "):
            self.assertNotIn(word, status)
        with self.assertRaises(ValueError):
            build["wifi_tree"](b"other")


if __name__ == "__main__":
    unittest.main()
