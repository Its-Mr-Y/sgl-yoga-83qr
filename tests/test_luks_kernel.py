"""Exercise both encrypted-root kernel profiles without Linux or block devices."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
luks = runpy.run_path(str(HERE.parent / "scripts/luks-kernel.py"))
build, validate = luks["build"], luks["validate"]
hw = runpy.run_path(str(HERE / "test_full_kernel.py"))
image = hw["fixture"]["image"]
config = runpy.run_path(str(HERE / "test_config.py"))
VM = config["board"].replace(config["line"], '""').replace("CONFIG_CMDLINE_FORCE=y\n", "")
VM += "CONFIG_SERIAL_AMBA_PL011=y\nCONFIG_SERIAL_AMBA_PL011_CONSOLE=y\n"
VM += "".join(f"CONFIG_{k}=y\n" for k in luks["full"]["parts"]["install"]["VM"]
              if f"CONFIG_{k}=y\n" not in VM)
ORIGINAL = (hw["CONFIG"], VM)


def with_crypt(text):
    return (text + "".join(f"CONFIG_{key}=y\n" for key in luks["ENABLE"] + luks["SELECTED"]
                           if f"CONFIG_{key}=y\n" not in text) + "CONFIG_BLK_DEV_LOOP_MIN_COUNT=0\n")


FINAL = tuple(map(with_crypt, ORIGINAL))


class LuksKernel(unittest.TestCase):
    def test_profiles(self):
        for virtual in (False, True):
            text = FINAL[virtual]
            validate(text, virtual)
            with self.assertRaises(ValueError):
                validate(text, not virtual)
            for key in ("BLK_DEV_DM", "MD", "DM_CRYPT", "BLK_DEV_LOOP", "CRYPTO_AES",
                        "CRYPTO_XTS", "CRYPTO_SHA256", "KEYS", "DEVTMPFS", "CRYPTO_SKCIPHER",
                        "VIRTIO_BLK" if virtual else "ATH12K"):
                with self.subTest(virtual=virtual, key=key), self.assertRaises(ValueError):
                    validate(text.replace(f"CONFIG_{key}=y\n", ""), virtual)
            with self.assertRaisesRegex(ValueError, "loop"):
                validate(text.replace("LOOP_MIN_COUNT=0", "LOOP_MIN_COUNT=8"), virtual)
            for key in ("MODULES", "BLK_DEV_MD", "USB_STORAGE", "MD_RAID0", "DM_INIT", "DM_SNAPSHOT",
                        "DM_MULTIPATH", "DM_CRYPT", "CRYPTO_USER_API_SKCIPHER", "CRYPTO_USER_API_HASH",
                        "BLK_DEV_NVME" if virtual else "VIRTIO_BLK"):
                with self.subTest(virtual=virtual, key=key), self.assertRaises(ValueError):
                    validate(text + f"CONFIG_{key}=y\n", virtual)
            with self.assertRaises(ValueError):
                validate(text + "CONFIG_SOMETHING=m\n", virtual)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        work = Path(tmp.name)
        self.src, self.stage = work / "linux-7.4", work / "stage"
        self.stage.mkdir()
        (work / "linux-7.4.tar.xz").touch()
        for path, names in luks["OPTIONS"].items():
            dest = self.src / path
            dest.parent.mkdir(parents=True)
            dest.write_text("".join(f"config {s}\n" for s in names))
        self.inputs = {
            work / "out/full-xrjwebtd/Image": image(ORIGINAL[0]),
            work / "out/full-xrjwebtd/full.config": ORIGINAL[0].encode(),
            work / "out/installer-x77256zj/virtual-Image": image(ORIGINAL[1]),
        }
        for path, body in self.inputs.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        self.record = {"sha256": {p.name: sha256(d).hexdigest() for p, d in self.inputs.items()}}
        self.record["rehearsal"] = {"sha256": {"SGL.EFI": self.record["sha256"]["virtual-Image"]}}
        for name in ("v13-build.json", "v17-build.json"):
            (work / name).write_text(json.dumps(self.record))
        self.calls, self.fault = [], None

        def fake_run(*args):
            if args[0] == "bash":
                cfg = args[3]
                virtual = cfg.parent.name == "luks-vm-kernel"
                self.assertEqual(cfg.read_bytes(), ORIGINAL[virtual].encode())
                self.assertEqual(args[-3:], ("--set-val", "BLK_DEV_LOOP_MIN_COUNT", "0"))
                return
            virtual = "O=" + str(work / "luks-vm-kernel") in args
            obj = work / ("luks-vm-kernel" if virtual else "luks-yoga-kernel")
            self.assertIn("O=" + str(obj), args)
            self.calls.append((virtual, args[-1]))
            cfg = obj / ".config"
            if args[-1] == "olddefconfig":
                cfg.write_bytes(FINAL[virtual].encode())
            if virtual and self.fault == args[-1]:
                cfg.write_bytes(ORIGINAL[virtual].encode())
            if args[-1] == "Image":
                output = obj / "arch/arm64/boot/Image"
                output.parent.mkdir(parents=True, exist_ok=True)
                stale = virtual and self.fault == "stale"
                output.write_bytes(image((ORIGINAL if stale else FINAL)[virtual]))

        for mock in (patch.dict(luks["v1"], source=lambda: None),
                     patch.dict(build.__globals__, WORK=work, OUT=work / "out", SRC=self.src,
                                RESULTS=work, run=fake_run)):
            mock.start()
            self.addCleanup(mock.stop)

    def test_pin_both_kernels(self):
        for path, original in self.inputs.items():
            path.write_bytes(b"changed")
            with self.subTest(name=path.name), self.assertRaisesRegex(ValueError, "hash mismatch"):
                build(self.stage)
            path.write_bytes(original)
        self.assertFalse(self.calls)
        (self.src / "drivers/block/Kconfig").write_text("config BLK_DEV_LOOP\n")
        with self.assertRaisesRegex(ValueError, "BLK_DEV_LOOP_MIN_COUNT"):
            build(self.stage)
        self.assertFalse(self.calls)

    def test_stage_only_after_both_pass(self):
        for self.fault in ("olddefconfig", "Image", "stale"):
            with self.subTest(fault=self.fault), self.assertRaises(ValueError):
                build(self.stage)
            self.assertFalse(list(self.stage.iterdir()))
        self.fault = None
        self.calls.clear()
        hardware, virtual = build(self.stage)
        self.assertEqual((hardware, virtual), (self.stage / "Image", self.stage / "virtual-Image"))
        self.assertEqual(self.calls, [(v, t) for v in (False, True) for t in ("olddefconfig", "Image")])
        for i, (kernel, name) in enumerate(((hardware, "luks.config"), (virtual, "luks-vm.config"))):
            self.assertEqual((self.stage / name).read_bytes(), FINAL[i].encode())
            self.assertEqual(luks["embedded_config"](kernel.read_bytes()), FINAL[i].encode())
        for path, data in self.inputs.items():
            self.assertEqual(path.read_bytes(), data)
        with self.assertRaisesRegex(ValueError, "already exists"):
            build(self.stage)


if __name__ == "__main__":
    unittest.main()
