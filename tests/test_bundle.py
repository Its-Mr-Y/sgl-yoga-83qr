"""RAM payload staging and tamper tests, no filesystem tools or mounts."""
import gzip
from hashlib import sha256
import os
from pathlib import Path
import runpy
import stat
import subprocess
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
    def test_diskless_ram_guest(self):
        args = vm["command"]("guest", "ram")
        for flag in ("-drive", "-blockdev", "-device", "-dtb", "-bios"):
            self.assertNotIn(flag, args)
        self.assertEqual(args[args.index("-nic")+1], "none")
        self.assertIn("-no-user-config", args)
        self.assertIn("-nodefaults", args)
        self.assertEqual(args[args.index("-initrd")+1], "vm-ram.cpio.gz")
        self.assertIn("rdinit=/sgl-ram-check sgl_virt_ram", args[-1])
        steps = [b"SGL-83QR: " + step + b"\r\n" for step in vm["RAM_STEPS"]]
        steps.append(b"systemd[1]: Reached target multi-user.target")
        self.assertTrue(vm["observed"]("ram", b"".join(steps)))
        for idx in range(len(steps)):
            self.assertFalse(vm["observed"]("ram", b"".join(steps[:idx] + steps[idx+1:])))
        self.assertFalse(vm["observed"]("ram", b"".join(reversed(steps))))
        with self.assertRaises(ValueError):
            vm["observed"]("ram", b"".join(steps) + b"\nSGL-83QR: RAM-FAIL copy")

    def test_vm_init_stays_out_of_hardware_media(self):
        archive, root, digest = synthetic()
        combined = m["bundle"](archive, root, digest)
        private = vm["ram_archive"](combined, digest)
        original = {n: (mode, data) for n, mode, _, data in m["walk"](combined)}
        after = {n: (mode, data) for n, mode, _, data in m["walk"](private)}
        self.assertNotIn("sgl-ram-check", original)
        self.assertEqual(after.pop("sgl-ram-check"),
                         (stat.S_IFREG | 0o755, (ROOT / "scripts/ram-init").read_bytes()))
        self.assertEqual(after, original)
        with self.assertRaises(ValueError):
            vm["ram_archive"](private, digest)
        with self.assertRaises(ValueError):
            vm["ram_archive"](combined, "0"*64)

    @unittest.skipUnless(os.name == "posix", "requires a POSIX shell")
    def test_ram_disk_guards(self):
        script = ROOT / "scripts/ram-init"
        subprocess.run(["sh", "-n", script], check=True)
        code = script.read_text()
        helpers = code[code.index("only_ram()"):code.index("\nsys=/sys")]
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            block = base / "block/ram0"
            block.mkdir(parents=True)
            (base / "self").mkdir()
            info = base / "self/mountinfo"
            good = "19 1 1:0 / /newroot ro,relatime - ext4 /dev/ram0 ro\n"
            info.write_text(good)
            (block / "ro").write_text("0\n")
            (block / "dev").write_text("1:0\n")

            def accepted():
                # Evaluate only predicate functions using temporary plain files.
                snippet = 'sys="$1"\nproc="$1"\n' + helpers + "\nonly_ram && readonly_root\n"
                return subprocess.run(["sh", "-c", snippet, "fixture", td]).returncode == 0

            self.assertTrue(accepted())
            for old, new in [("ro,", "rw,"), ("ext4", "tmpfs"), ("1:0", "1:1"), ("/newroot", "/")]:
                info.write_text(good.replace(old, new))
                self.assertFalse(accepted())
            info.write_text(good)
            (block / "dev").write_text("8:0\n")
            self.assertFalse(accepted())
            (block / "dev").write_text("1:0\n")
            (block.parent / "vda").mkdir()
            self.assertFalse(accepted())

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
