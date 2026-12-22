"""Dry test of the v1.5 dual-boot rehearsal. No guests or block devices."""
from binascii import crc32
from hashlib import sha256
from pathlib import Path
import runpy
import struct
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch
from uuid import UUID


api = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/rehearse-candidate.py"))
vm = api["vm"]


class CandidateRehearsal(unittest.TestCase):
    def test_synthetic_gpt_and_sentinels_in_memory(self):
        # Track sparse writes without even creating a large sparse file.
        sectors = {}
        position = 0

        def seek(offset):
            nonlocal position
            self.assertEqual(offset % 512, 0)
            position = offset // 512

        def write(data):
            nonlocal position
            self.assertEqual(len(data) % 512, 0)
            for i in range(0, len(data), 512):
                self.assertNotIn(position, sectors)
                sectors[position] = data[i:i + 512]
                position += 1

        disk = MagicMock()
        stream = disk.open.return_value.__enter__.return_value
        stream.seek.side_effect = seek
        stream.write.side_effect = write
        api["create_disk"](disk)
        disk.open.assert_called_once_with("xb")
        last = 33554431
        self.assertEqual(position, last + 1)
        self.assertEqual(sectors[0][450], 0xee)
        self.assertEqual(sectors[0][510:], b"\x55\xaa")
        tables = []
        for lba, alt, entry in ((1, last, 2), (last, 1, last - 32)):
            header = sectors[lba][:92]
            self.assertEqual(header[:8], b"EFI PART")
            crc = struct.unpack_from("<I", header, 16)[0]
            header[16:20] = bytes(4)
            self.assertEqual(crc32(header), crc)
            self.assertEqual(struct.unpack_from("<4Q", header, 24), (lba, alt, 34, last - 33))
            self.assertEqual(struct.unpack_from("<QII", header, 72), (entry, 128, 128))
            table = b"".join(sectors[i] for i in range(entry, entry + 32))
            self.assertEqual(crc32(table), struct.unpack_from("<I", header, 88)[0])
            tables.append(table)
        self.assertEqual(*tables)
        self.assertFalse(any(table[5*128:]))
        start = 2048
        for i, size_mib in enumerate((256, 16, 512, 256, 8192)):
            end = start + size_mib * 2048 - 1
            self.assertEqual(struct.unpack_from("<QQ", table, i*128 + 32), (start, end))
            if i < 4:
                for lba in (start, end):
                    self.assertIn(f"sentinel p{i+1}".encode(), sectors[lba])
            else:
                self.assertFalse(any(start <= n <= end for n in sectors))
                self.assertFalse(any(table[4*128 + 56:5*128]))
                self.assertEqual(str(UUID(bytes_le=table[512:528])), "b5228af3-2ce4-48f6-9bf0-ed53d14883c1")
            start = end + 1

    def test_hash_excludes_only_reserved_partition(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mock"
            data = b"ABCDEFGHIJ"
            path.write_bytes(data)
            with patch.dict(vm, DISK_BYTES=10, disk_identity=Mock(return_value=1)), \
                    patch.dict(api["outside_hash"].__globals__, START=2, LENGTH=5):
                baseline = api["outside_hash"](path, 1)
                self.assertEqual(baseline, sha256(b"ABHIJ").hexdigest())
                for i in range(len(data)):
                    path.write_bytes(data[:i] + b"z" + data[i+1:])
                    self.assertEqual(api["outside_hash"](path, 1) == baseline, 2 <= i < 7)
                with self.assertRaisesRegex(ValueError, "disk changed"):
                    api["outside_hash"](path, 2)

    def test_install_log_requires_real_milestones(self):
        log = (b"SGL-83QR: INSTALLER-PID1\nSGL-83QR: INSTALLER-READY\n"
               b"SGL-83QR: INSTALL-PASS\nreboot: Power down\n")
        self.assertTrue(vm["observed"]("install", log))
        for marker in log.splitlines():
            self.assertFalse(vm["observed"]("install", log.replace(marker, b"")))

    def test_private_disk_and_kernel_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            kernel, initrd = stage / "virtual-Image", stage / "installed.cpio.gz"
            boot = Mock()
            digest = Mock(return_value="unchanged")
            with patch.dict(vm, boot=boot, disk_identity=Mock(return_value=(1, 2))), \
                    patch.dict(api["run_guests"].__globals__, create_disk=Mock(), outside_hash=digest), \
                    patch("builtins.print"):
                api["run_guests"](stage, kernel, b"vm", b"installed", [])
            self.assertEqual(digest.call_count, 3)
            self.assertEqual([c.args[1:4] for c in boot.call_args_list],
                             [("install", kernel, stage / "private.cpio.gz"), ("disk", kernel, initrd)])
            self.assertEqual(initrd.read_bytes(), b"installed")

    def test_writes_outside_p5_abort(self):
        for n in (1, 2):
            with tempfile.TemporaryDirectory() as tmp:
                stage = Path(tmp)
                digest = Mock(side_effect=["ok"]*n + ["changed"])
                with patch.dict(vm, boot=Mock(), disk_identity=Mock(return_value=1)), \
                        patch.dict(api["run_guests"].__globals__, create_disk=Mock(), outside_hash=digest), \
                        patch("builtins.print"):
                    with self.assertRaisesRegex(ValueError, "outside p5"):
                        api["run_guests"](stage, stage / "virtual-Image", b"vm", b"installed", [])
                    self.assertEqual(vm["boot"].call_count, n)

    def test_refuse_non_yoga_archive(self):
        folder = Path("example")
        image = b"image"
        kernel = b"yoga-kernel"
        with patch.dict(api["restore"], report=Mock(return_value={}), regular=Mock(return_value=131072000),
                        checked_iso=Mock()), patch.object(Path, "read_bytes", return_value=image), \
                patch.dict(api["candidate"].__globals__, YOGA_SHA=sha256(kernel).hexdigest(),
                           files=Mock(return_value={"SGL.EFI": kernel, "INITRD.GZ": b"invalid"})), \
                patch.dict(api["archive"], read=Mock(return_value={"install-mode": b"vm\n"}), repack=Mock()):
            with self.assertRaisesRegex(ValueError, "manual dual-boot installer"):
                api["candidate"](folder)
            api["archive"]["repack"].assert_not_called()
