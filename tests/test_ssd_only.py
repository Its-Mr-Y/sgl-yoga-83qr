"""Check the isolated Mahua DTB change, initramfs preservation and refusal paths."""
import gzip
import io
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
tool = runpy.run_path(str(ROOT / "scripts/ssd-only.py"))
sha = tool["sha"]
repack = tool["repack"]
OLD, NEW = b"old-tree", b"new-tree" + bytes(16)
V12 = ROOT / "work/SGL-83QR-v1.2.img"


def fixture(mode=b"yoga\n", line=None):
    out, records = io.BytesIO(), {}
    for name, body in (("init", b"test\n"), ("install-mode", mode),
                       ("payload/YOGA.DTB", OLD), ("payload/system.ext4", b"x"*7901),
                       ("payload/SHA256.TXT", line or sha(OLD).encode() + b"  YOGA.DTB\n"),
                       ("TRAILER!!!", b"")):
        tool["arc"]["append"](out, records, name, 0o100755, body)
    return gzip.compress(out.getvalue() + bytes(-out.tell() % 512))


class SSDOnly(unittest.TestCase):
    def test_only_dtb_and_manifest_change(self):
        with patch.dict(repack.__globals__, ORIGINAL=sha(OLD), MODIFIED=sha(NEW)):
            test = fixture()
            before = tool["entries"](test)
            result = repack(test, NEW)
            after = tool["entries"](result)
            self.assertEqual(len(gzip.decompress(result)) % 512, 0)
            self.assertEqual(before.keys(), after.keys())
            self.assertEqual({k for k in after if before[k] != after[k]},
                             {"payload/YOGA.DTB", "payload/SHA256.TXT"})
            self.assertEqual(after["payload/YOGA.DTB"][1], sha(NEW))
            self.assertEqual(after["payload/SHA256.TXT"][1], sha(sha(NEW).encode() + b"  YOGA.DTB\n"))
            for bad in (fixture(mode=b"vm\n"), fixture(line=b"wrong\n"), result):
                with self.assertRaises(ValueError):
                    repack(bad, NEW)

    def test_refuse_foreign_inputs(self):
        with self.assertRaises(ValueError):
            tool["rebuild"](b"unrelated image")
        with self.assertRaises(ValueError):
            tool["ssd_tree"](b"wrong tree")
        with self.assertRaises(ValueError):
            tool["replace_files"](b"other disk", {})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.img"
            path.write_bytes(b"keep")
            with self.assertRaises(FileExistsError):
                tool["save"](path, b"new")
            self.assertEqual(path.read_bytes(), b"keep")

    @unittest.skipUnless(V12.is_file(), "Optional published v1.2 IMG unavailable")
    def test_actual_mahua_tree(self):
        raw = V12.read_bytes()
        tree = tool["files"](raw)["YOGA.DTB"]
        changed = tool["ssd_tree"](tree)
        parse = tool["audit"]["nodes"]
        old, new = parse(tree), parse(changed)
        self.assertEqual({p for p in new if old[p] != new[p]}, set(tool["RADIOS"]))
        for node in tool["RADIOS"]:
            self.assertEqual(new[node]["status"], b"disabled\0")
        for path, name in ((tool["SSD"], "status"), (tool["PHY"], "vdda-pll-supply"),
                           ("/soc@0/iommu@15480000", "phandle"), ("/soc@0/phy@faac00", "status")):
            with patch.dict(new[path], {name: b"bad"}), self.assertRaises(ValueError):
                tool["check_tree"](old, new)
        with self.assertRaises(ValueError):
            tool["ssd_tree"](changed)


if __name__ == "__main__":
    unittest.main()
