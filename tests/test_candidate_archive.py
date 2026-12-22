"""In-memory installer fixtures. These tests never run a boot script."""

import gzip
import io
from pathlib import Path
import runpy
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
archive = runpy.run_path(str(SCRIPTS / "candidate-archive.py"))
read, repack = archive["read"], archive["repack"]
record = runpy.run_path(str(SCRIPTS / "bundle-system.py"))["record"]


def fixture(*extra):
    raw = bytearray()
    record(raw, 1, 0o040755, ".", b"")
    record(raw, 2, 0o100755, "./init", b"old")
    record(raw, 3, 0o120777, "bin", b"usr/bin")
    record(raw, 4, 0o040500, "payload", b"")
    record(raw, 5, 0o100400, "payload/system.ext4", b"fixture" * 160000)
    for n, (name, mode, data) in enumerate(extra, 6):
        record(raw, n, mode, name, data)
    record(raw, 0, 0, "TRAILER!!!", b"")
    return gzip.compress(raw)


def records(data):
    return archive["arc"]["scan"](io.BytesIO(data))


class CandidateArchive(unittest.TestCase):
    def test_nested_repack_and_preservation(self):
        base = fixture()
        nested = repack(base, {"init": b"disk init"})
        raw = fixture(("payload/INITRD.GZ", 0o100400, base),
                      ("payload/SHA256.TXT", 0o100400, b"old sums"))
        changes = {"init": b"new installer", "payload/INITRD.GZ": nested,
                   "payload/SHA256.TXT": b"test"}
        disk = b"disk init"
        packed = repack(raw, changes, boot_disk=disk)
        before, after = records(raw), records(packed)
        self.assertEqual(list(after), [*before, "boot-disk"])
        self.assertEqual(int(after["boot-disk"][0][14:22], 16), 0o100755)
        self.assertEqual(len(gzip.decompress(packed)) % 512, 0)
        self.assertEqual(read(packed, set(changes) | {"boot-disk"}), {**changes, "boot-disk": disk})
        self.assertEqual(read(nested, {"init"}), {"init": disk})
        for name, old in before.items():
            if name not in changes:
                self.assertEqual(after[name], old)
            else:
                head = old[0]
                self.assertEqual(after[name][0], head[:54] + b"%08x" % len(changes[name]) + head[62:])
        self.assertEqual(packed, repack(raw, changes, boot_disk=disk))

    def test_requires_unique_existing_single_link_files(self):
        base = fixture()
        for name in ("absent", "bin", "payload", "./init", "/init"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                repack(base, {name: b"x"})
        with self.assertRaises(ValueError):
            read(base, {"absent"})
        for value in (b"", 5, "some path"):
            with self.assertRaises(ValueError):
                repack(base, {"init": value})
            with self.assertRaises(ValueError):
                repack(base, {}, boot_disk=value)
        with self.assertRaises(ValueError):
            repack(fixture(("boot-disk", 0o100755, b"x")), {}, boot_disk=b"again")
        raw = bytearray(gzip.decompress(base))
        start = raw.index(b"./init\0") - 110
        raw[start+38:start+46] = b"00000002"
        with self.assertRaises(ValueError):
            repack(gzip.compress(raw), {"init": b"unsafe"})

    def test_detects_malformed_input_even_after_requested_member(self):
        raw = gzip.decompress(fixture())
        bad_pad = raw.replace(b"old\0", b"old!", 1)
        bad = [gzip.compress(data) for data in (raw[:-10], raw + b"extra", bad_pad, b"070702" + raw[6:])]
        bad.extend(fixture((name, 0o100400, b"unsafe"))
                   for name in ("init", "../x", "/x", "bin/x", "./TRAILER!!!", "a//b"))
        for data in bad:
            with self.assertRaises(ValueError):
                read(data, {"init"})
            with self.assertRaises(ValueError):
                repack(data, {"init": b"new"})


if __name__ == "__main__":
    unittest.main()
