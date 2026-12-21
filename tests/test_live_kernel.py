"""Hardware RAM boot policy and a synthetic build. No Linux host or disk required."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
live = runpy.run_path(str(HERE.parent / "scripts/live-kernel.py"))
cfg = runpy.run_path(str(HERE / "test_config.py"))
validate, build = live["validate"], live["build"]
V12 = cfg["board"].replace(cfg["line"], '"' + live["V12_CMD"] + '"')
V12 += "CONFIG_EFI_EARLYCON=y\nCONFIG_SERIAL_AMBA_PL011=y\nCONFIG_SERIAL_AMBA_PL011_CONSOLE=y\n"
LIVE = V12.replace(live["V12_CMD"], live["LIVE_CMD"])
LIVE += "".join(f"CONFIG_{k}=y\n" for k in live["BUILTINS"] if f"CONFIG_{k}=y\n" not in LIVE)
LIVE += "CONFIG_BLK_DEV_RAM_COUNT=1\nCONFIG_BLK_DEV_RAM_SIZE=524288\n"


class LiveKernel(unittest.TestCase):
    def test_hardware_policy(self):
        validate(V12, live=False)
        validate(LIVE)
        self.assertIn("earlycon=efifb keep_bootcon ignore_loglevel", LIVE)
        self.assertIn(" ro systemd.unit=multi-user.target systemd.show_status=yes "
                      "systemd.log_target=console systemd.log_color=0", LIVE)
        self.assertTrue({"BLK_DEV_RAM", "EXT4_FS", "CGROUPS", "TMPFS_XATTR"}
                        .issubset(live["BUILTINS"]))
        self.assertFalse(any(k.startswith("VIRTIO") for k in live["BUILTINS"]))
        for key in cfg["disabled"]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(LIVE + key + "=y\n")
        for key in (*live["BUILTINS"], "EFI_EARLYCON", "CMDLINE_FORCE"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(LIVE.replace(f"CONFIG_{key}=y", f"CONFIG_{key}=m"))

    def test_bad_command_or_ram_settings(self):
        for bad in (V12, LIVE.replace("keep_bootcon ", ""), LIVE.replace(" ro ", " rw "),
                    LIVE.replace("rdinit=/init", "rdinit=/sgl-ram-check"),
                    LIVE.replace("console=tty0", "console=ttyAMA0"),
                    LIVE.replace("RAM_COUNT=1", "RAM_COUNT=2"),
                    LIVE.replace("RAM_SIZE=524288", "RAM_SIZE=262144"),
                    'CONFIG_CMDLINE="rw"\n' + LIVE):
            with self.assertRaises(ValueError):
                validate(bad)

    def test_isolated_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            src, out, obj = work / "linux-7.4", work / "out", work / "live-yoga-kernel"
            src.mkdir()
            (work / "linux-7.4.tar.xz").touch()
            original = out / "v12/v12.config"
            original.parent.mkdir(parents=True)
            record = work / "record.json"
            record.write_text(json.dumps({"sha256": {"v12.config": sha256(V12.encode()).hexdigest()}}))
            stage = out / "private"
            stage.mkdir()
            calls = []
            faults = set()

            def fake_run(*args):
                config = obj / ".config"
                if args[0] == "bash":
                    self.assertEqual(args[1:4], (src / "scripts/config", "--file", config))
                    self.assertEqual(config.read_bytes(), V12.encode())
                    self.assertEqual(args[-3:], ("--set-str", "CMDLINE", live["LIVE_CMD"]))
                    self.assertFalse(any(str(x).startswith("VIRTIO") for x in args))
                    return
                self.assertIn("O=" + str(obj), args)
                self.assertEqual(args[-2], "-j8")
                calls.append(args[-1])
                if args[-1] == "olddefconfig":
                    config.write_bytes(LIVE.encode())
                if args[-1] in faults:
                    config.write_bytes((LIVE + "CONFIG_PCI=y\n").encode())
                if args[-1] == "Image":
                    dest = obj / "arch/arm64/boot/Image"
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    image = runpy.run_path(str(HERE / "test_iso.py"))["payloads"]()["EFI/BOOT/BOOTAA64.EFI"]
                    if "stale" not in faults:
                        image += (live["LIVE_CMD"] + "\0").encode("utf-16le")
                    dest.write_bytes(image)

            context = dict(WORK=work, OUT=out, SRC=src, RECORD=record, run=fake_run)
            with patch.dict(build.__globals__, context), patch.dict(live["v1"], source=lambda: None), \
                    patch("os.cpu_count", return_value=32):
                original.write_bytes(b"wrong config")
                with self.assertRaisesRegex(ValueError, "hash mismatch"):
                    build(stage)
                self.assertFalse(obj.exists())
                original.write_bytes(V12.encode())
                for fault in ("olddefconfig", "Image", "stale"):
                    calls.clear()
                    faults.add(fault)
                    with self.subTest(fault=fault), self.assertRaises(ValueError):
                        build(stage)
                    self.assertEqual(len(calls), 1 if fault == "olddefconfig" else 2)
                    self.assertFalse(list(stage.iterdir()))
                    faults.clear()
                self.assertEqual(build(stage), stage / "Image")
                self.assertEqual((stage / "live.config").read_bytes(), LIVE.encode())
                self.assertEqual(original.read_bytes(), V12.encode())
                with self.assertRaisesRegex(ValueError, "already exists"):
                    build(stage)


if __name__ == "__main__":
    unittest.main()
