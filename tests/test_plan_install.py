"""Synthetic offline inventories only. No real disk information is requested."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/plan-install.py"
module = runpy.run_path(str(SCRIPT))
plan, inventory = module["plan"], module["inventory"]
GIB, MIB = 1024**3, 1024**2
TARGET = "nvme0n1"


def drive(**attrs):
    return {"name": TARGET, "type": "disk", "tran": "nvme", "size": 256 * GIB,
            "log-sec": 512, "phy-sec": 4096, "rm": False, "hotplug": False,
            "ro": False, "mountpoints": [None], "fstype": None, "pttype": None,
            "pkname": None, **attrs}


def preview(*rows, target=TARGET, payload=8 * GIB, home=0):
    return plan({"blockdevices": list(rows)}, target, payload, home)


class OfflinePlanner(unittest.TestCase):
    def test_aligned_gpt_and_payload(self):
        for logical, physical in ((512, 512), (512, 4096), (4096, 4096)):
            for home in (0, 32):
                with self.subTest(logical=logical, physical=physical, home=home):
                    size = 256 * GIB + 123 * physical
                    disk = drive(size=size, **{"log-sec": logical, "phy-sec": physical})
                    result = preview(disk, home=home)
                    self.assertEqual(result, preview(disk, home=home))
                    self.assertEqual(result["mode"], "offline-preview")
                    parts = result["partitions"]
                    self.assertEqual([p["role"] for p in parts],
                                     ["esp", "root"] + (["home"] if home else []))
                    self.assertEqual(parts[0]["size_bytes"], GIB)
                    if home:
                        self.assertEqual(parts[-1]["size_bytes"], home * GIB)
                    self.assertGreaterEqual(parts[0]["first_lba"], 2 + 16384 // logical)
                    self.assertLess(parts[-1]["last_lba"], size // logical - 1 - 16384 // logical)
                    for i, p in enumerate(parts):
                        start, end = p["first_lba"], p["last_lba"] + 1
                        self.assertEqual(start * logical % MIB, 0)
                        self.assertEqual(end * logical % MIB, 0)
                        self.assertEqual((end - start) * logical, p["size_bytes"])
                        if i:
                            self.assertEqual(start, parts[i-1]["last_lba"] + 1)
                    root_bytes = parts[1]["size_bytes"]
                    preview(disk, payload=root_bytes, home=home)
                    with self.assertRaises(ValueError):
                        preview(disk, payload=root_bytes + 1, home=home)

    def test_ambiguous_or_wrong_target(self):
        usb = drive(name="sda", tran="usb", rm=True, mountpoints=["/media/boot"])
        self.assertEqual(preview(usb, drive())["device"], TARGET)
        for rows in [[], [usb], [drive(name="sda", tran="sata")], [drive(), drive()],
                     [drive(), drive(name="nvme1n1")], [drive(name="nvme1n1")],
                     [drive(tran="usb")], [drive(type="part")], [drive(tran=None)]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                preview(*rows)
        for target in ("sda", "/dev/nvme0n1", "nvme0n1p1", "nvme1n1", ""):
            with self.subTest(target=target), self.assertRaises(ValueError):
                preview(usb, drive(), target=target)

    def test_existing_content_or_in_use(self):
        part = drive(type="part", name="nvme0n1p1", pkname=TARGET, fstype="ntfs")
        holder = drive(type="crypt", name="dm-0", pkname=TARGET)
        for row in (part, holder):
            with self.assertRaises(ValueError):
                preview(drive(children=[row]))
            with self.assertRaises(ValueError):
                preview(drive(), row)
        for changes in (dict(pttype="gpt"), dict(pttype="dos"), dict(fstype="BitLocker"),
                        dict(fstype="LVM2_member"), dict(mountpoints=["/"]),
                        dict(mountpoints=["[SWAP]"]), dict(mountpoints=[None, "/boot"]),
                        dict(ro=True), dict(hotplug=1), dict(rm=True), dict(ro="0"),
                        dict(pkname="dm-0"), dict(children=None)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                preview(drive(**changes))

    def test_missing_and_invalid_values(self):
        for field in drive():
            disk = drive()
            del disk[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                preview(disk)
        for fields in ({"size": True}, {"size": 4096}, {"size": 123456789123},
                       {"size": "256G"}, {"log-sec": 1024}, {"phy-sec": 0},
                       {"log-sec": 4096, "phy-sec": 512}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                preview(drive(**fields))
        for payload, home in ((0, 0), (-1, 0), (1, -1), (1, 256)):
            with self.assertRaises(ValueError):
                preview(drive(), payload=payload, home=home)

    def test_regular_file_and_cli(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "synthetic.json"
            command = [sys.executable, "-B", str(SCRIPT), str(path),
                       "--target", TARGET, "--rootfs-bytes", str(8 * GIB)]
            with self.assertRaises(ValueError):
                inventory(path.parent)
            with self.assertRaises(FileNotFoundError):
                inventory(path)
            path.write_text('{"blockdevices":[],"blockdevices":[]}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                inventory(path)
            for mounted in (False, True):
                disk = drive(mountpoints=["/private-marker"] if mounted else [None],
                             serial="private-marker")
                data = json.dumps({"blockdevices": [disk]}).encode()
                path.write_bytes(data)
                run = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(path.read_bytes(), data)
                self.assertNotIn("private-marker", run.stdout + run.stderr)
                if mounted:
                    self.assertNotEqual(run.returncode, 0)
                    self.assertFalse(run.stdout)
                else:
                    self.assertEqual(run.returncode, 0, run.stderr)
                    self.assertEqual(json.loads(run.stdout), preview(disk))


if __name__ == "__main__":
    unittest.main()
