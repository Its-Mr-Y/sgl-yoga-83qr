"""Exercise VM policies and GPT bytes with synthetic data and no block devices."""
from contextlib import redirect_stdout
from hashlib import sha256
import io
import lzma
from pathlib import Path
import runpy
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
h = runpy.run_path(str(ROOT / "scripts/test-next.py"))
vm = runpy.run_path(str(ROOT / "scripts/rehearse.py"))
cfg = runpy.run_path(str(ROOT / "tests/test_config.py"))


class PreviewTests(unittest.TestCase):
    def test_published_media(self):
        name, data = "trial.img", b"published"
        digest = sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            source = Path(tmp)
            raw = source / name
            backup = source / (name + ".xz")
            for index, content in enumerate((data, b"regenerated", None)):
                output = source / str(index)
                output.mkdir()
                if content is None:
                    raw.unlink()
                else:
                    raw.write_bytes(content)
                backup.write_bytes(b"unused" if index == 0 else lzma.compress(data))
                args = (source, output, name, len(data), digest)
                self.assertEqual(h["published_copy"](*args).read_bytes(), data)
                self.assertEqual((output / (name + ".sha256")).read_bytes(),
                                 f"{digest}  {name}\n".encode())
                with self.assertRaises(FileExistsError):
                    h["published_copy"](*args)
                self.assertEqual(raw.read_bytes() if raw.exists() else None, content)

    def test_reject_unpublished_media(self):
        data = b"published"
        bad = [None, b"damaged", lzma.compress(data)[:-3]]
        bad.extend(lzma.compress(d) for d in (data[:-1], data + b"!", data.upper()))
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            source = Path(tmp)
            (source / "trial.iso").write_bytes(data.upper())
            for index, content in enumerate(bad):
                output = source / str(index)
                output.mkdir()
                if content is not None:
                    (source / "trial.iso.xz").write_bytes(content)
                with self.subTest(index=index), self.assertRaises(ValueError):
                    h["published_copy"](source, output, "trial.iso", len(data), sha256(data).hexdigest())
                self.assertFalse((output / "trial.iso.sha256").exists())

    def test_vm_only_kernel(self):
        virtual = cfg["board"].replace(cfg["line"], '""').replace("CONFIG_CMDLINE_FORCE=y\n", "")
        virtual += "CONFIG_SERIAL_AMBA_PL011=y\nCONFIG_SERIAL_AMBA_PL011_CONSOLE=y\n"
        virtual += "".join(f"CONFIG_{v}=y\n" for v in h["BUILTINS"] if f"CONFIG_{v}=y" not in virtual)
        virtual += "".join(f"CONFIG_{k}={v}\n" for k, v in h["BRD"].items())
        disk = virtual.replace('CONFIG_CMDLINE=""', 'CONFIG_CMDLINE="' + h["DISK_CMD"] + '"')
        disk += "CONFIG_CMDLINE_FORCE=y\n"
        h["check_virtual"](virtual)
        with self.assertRaises(ValueError):
            h["check_virtual"](virtual.replace("CONFIG_BLK_DEV_RAM_COUNT=1", "CONFIG_BLK_DEV_RAM_COUNT=2"))
        h["check_virtual"](disk, True)
        for text, gpt in [(virtual, False), (disk, True)]:
            with self.assertRaises(ValueError):
                cfg["validate"](text)
            with self.assertRaises(ValueError):
                h["check_virtual"](text, not gpt)
            for key in ("PCI", "BLK_DEV_NVME", "USB_STORAGE", "MODULES", "SCSI"):
                with self.assertRaises(ValueError):
                    h["check_virtual"](text + f"CONFIG_{key}=y\n", gpt)
        with self.assertRaises(ValueError):
            h["check_virtual"](disk.replace(" ro ", " rw "), True)

    def test_commands(self):
        for mode in ("system", "systemd", "rescue", "gpt"):
            cmd = h["gpt_command"]("QEMU_EFI.fd") if mode == "gpt" else h["command"]("Image", mode)
            self.assertEqual(cmd[cmd.index("-nic")+1], "none")
            self.assertNotIn("-dtb", cmd)
            self.assertIn("-nodefaults", cmd)
            if mode == "rescue":
                self.assertNotIn("-drive", cmd)
                self.assertIn("-initrd", cmd)
                continue
            self.assertEqual(cmd.count("-drive"), 1)
            option = cmd[cmd.index("-drive")+1]
            self.assertIn("format=raw,readonly=on", option)
            self.assertNotIn("/", option)
            if mode == "gpt":
                self.assertNotIn("-kernel", cmd)
                self.assertNotIn("-append", cmd)
                self.assertIn("-bios", cmd)
                self.assertIn("root=/dev/vda2", h["DISK_CMD"])
            else:
                self.assertIn("rootflags=noload ro", cmd[-1])

    def test_stage_markers(self):
        ok = h["observed"]
        self.assertTrue(ok("rescue", b"SGL-83QR: RESCUE-USERSPACE-PASS"))
        self.assertFalse(ok("rescue", b"SGL-83QR: VIRT-USERSPACE-PASS"))
        self.assertFalse(ok("system", b"systemd[1]: Starting"))
        self.assertTrue(ok("system", b"SGL-83QR: SYSTEM-ROOT-PASS"))
        ready = b"systemd[1]: Reached target multi-user.target - Multi-User System."
        self.assertTrue(ok("systemd", ready))
        self.assertFalse(ok("gpt", ready))
        full = b"EFI stub: Booting Linux Kernel...\n vda: vda1 vda2\nEXT4-fs (vda2): mounted\n" + ready
        self.assertTrue(ok("gpt", full))
        for error in (b"Oops:", b"Kernel panic", b"SYSTEM-ROOT-FAIL", b"Entering emergency mode"):
            with self.assertRaises(ValueError):
                ok("gpt", full + error)

    def test_gpt_roundtrip(self):
        # Sparse temporary file. No media formatting, mounting or system device calls.
        for sector in (512, 4096):
            layout = vm["synthetic"](129 * vm["MIB"], sector)
            with tempfile.TemporaryFile() as disk:
                disk.truncate(layout["disk_bytes"])
                chunks = vm["metadata"](layout)
                for offset, data in chunks.items():
                    disk.seek(offset)
                    disk.write(data)
                vm["audit"](disk, layout)
                for off in chunks:
                    with self.subTest(sector=sector, offset=off):
                        pos = off + (510 if off == 0 else 16)
                        disk.seek(pos)
                        old = disk.read(1)
                        disk.seek(pos)
                        disk.write(bytes([old[0] ^ 1]))
                        with self.assertRaises(ValueError):
                            vm["audit"](disk, layout)
                        disk.seek(pos)
                        disk.write(old)
                vm["audit"](disk, layout)

    def test_exclusive_copy_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "payload"
            part = {"first_lba": 1, "size_bytes": 1024}
            path.write_bytes(b"a" * 1025)
            disk = io.BytesIO(b"b" * 2048)
            with self.assertRaises(ValueError):
                vm["copy_and_verify"](disk, path, part)
            path.write_bytes(b"a" * 1024)
            vm["copy_and_verify"](disk, path, part)
            self.assertEqual(disk.getvalue(), b"b"*512 + b"a"*1024 + b"b"*512)

    def test_only_verified_previews_exported(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            stage = Path(tmp) / "preview-test"
            dest = Path(tmp) / "copies"
            stage.mkdir()
            dest.mkdir()
            label = "SGL-83QR-v1.2-combined-preview.img"
            for name in (label, "simulation.raw", "base.ext4", "system.log"):
                (stage / name).write_bytes(b"fixture")
            hashes = {p.name: h["sha"](p) for p in stage.iterdir()}
            h["export_results"](stage, dest, {"sha256": hashes})
            self.assertEqual({p.name for p in (dest / stage.name).iterdir()},
                             {label, label + ".sha256", "preview-results.json"})
            (stage / label).write_bytes(b"modified")
            second = Path(tmp) / "second"
            second.mkdir()
            with self.assertRaisesRegex(ValueError, "source changed"):
                h["export_results"](stage, second, {"sha256": hashes})
            self.assertFalse((second / stage.name / label).exists())

    def test_no_malformed_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for name in ("/dev/sda", "../preview-1234abcd", "preview-1234abcd/other", "preview-*"):
                with self.assertRaisesRegex(ValueError, "Expected a preview"):
                    h["read_preview"](base, name, base, {})
            folder = base / "preview-abcd_123"
            folder.mkdir()
            (folder / "preview-results.json").write_text('{"task":"all","tests":{}}')
            with self.assertRaisesRegex(ValueError, "incomplete"):
                h["read_preview"](base, folder.name, base, {})
        bad = vm["synthetic"](123456)
        bad["partitions"][1]["first_lba"] = 1
        with self.assertRaises(ValueError):
            vm["metadata"](bad)
        with self.assertRaises(ValueError):
            h["command"]("Image", "unknown")


if __name__ == "__main__":
    unittest.main()
