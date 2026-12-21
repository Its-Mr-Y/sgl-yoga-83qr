"""RAM payload staging and tamper tests, no filesystem tools or mounts."""
import gzip
from hashlib import sha256
from pathlib import Path
import runpy
import stat
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
m = runpy.run_path(str(ROOT / "scripts/bundle-system.py"))
vm = runpy.run_path(str(ROOT / "scripts/test-next.py"))
raw = ROOT / "work/SGL-83QR-v1.2.img"


def synthetic():
    archive = bytearray()
    m["record"](archive, 1, stat.S_IFREG | 0o755, "init", b"not bootable")
    m["record"](archive, 2, stat.S_IFCHR | 0o600, "dev/console", b"")
    m["record"](archive, 0, 0, "TRAILER!!!", b"")
    root = bytearray(65536)
    # Mock bytes only, never mount this fixture.
    root[1080:1082] = b"\x53\xef"
    return archive, root, sha256(root).hexdigest()


class Staging(unittest.TestCase):
    def test_preserve_and_verify(self):
        archive, root, digest = synthetic()
        result = m["bundle"](archive, root, digest)
        end = list(m["walk"](archive))[-1][2]
        self.assertEqual(result[:end], archive[:end])
        files = {n: (mode, data) for n, mode, _, data in m["walk"](result)}
        self.assertEqual(files["payload/system.ext4"], (stat.S_IFREG | 0o400, root))
        self.assertEqual(files["payload/SHA256.TXT"][1], f"{digest}  system.ext4\n".encode())
        self.assertEqual(len(result) % 512, 0)
        with self.assertRaises(ValueError):
            m["bundle"](result, root, digest)
        with self.assertRaises(ValueError):
            m["bundle"](archive, root, "0"*64)
        for offset in [result.index(root) + 99, result.index(digest.encode())]:
            bad = result.copy()
            bad[offset] ^= 1
            with self.assertRaises(ValueError):
                m["verify"](bad, digest)
        with self.assertRaises(ValueError):
            m["verify"](result[:-512], digest)

    def test_preview_is_diskless(self):
        cmd = vm["command"]("Image", "combined")
        self.assertNotIn("-drive", cmd)
        self.assertIn("combined.cpio.gz", cmd)
        passed = b"SGL-83QR: RESCUE-USERSPACE-PASS"
        self.assertFalse(vm["observed"]("combined", passed))
        self.assertTrue(vm["observed"]("combined", b"SGL-83QR: PAYLOAD-PASS\n" + passed))
        with self.assertRaises(ValueError):
            vm["observed"]("combined", passed + b"SGL-83QR: PAYLOAD-FAIL")

    def test_no_clobber(self):
        archive, root, digest = synthetic()
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            rd, fs = d / "rd.gz", d / "fs"
            rd.write_bytes(gzip.compress(archive))
            fs.write_bytes(root)
            out = m["create"](d, rd, fs, digest)
            m["verify"](gzip.decompress(out.read_bytes()), digest)
            with self.assertRaises(FileExistsError):
                m["create"](d, rd, fs, digest)

    @unittest.skipUnless(raw.is_file(), "requires verified v1.2 image")
    def test_real_cpio_structure(self):
        media = runpy.run_path(str(ROOT / "scripts/pack-v11.py"))
        disk = raw.read_bytes()
        offset = media["OFFSET"]
        read = m["v1"]["fat_reader"](disk, offset, (len(disk)-offset)//512)
        base = gzip.decompress(read("INITRD.GZ"))
        entries = list(m["walk"](base))
        self.assertIn("usr/bin/sha256sum", [e[0] for e in entries])
        _, root, digest = synthetic()
        data = m["bundle"](base, root, digest)
        self.assertEqual(base[:entries[-1][2]], data[:entries[-1][2]])
        m["v1"]["check_initrd"](gzip.compress(data, compresslevel=1))


if __name__ == "__main__":
    unittest.main()
