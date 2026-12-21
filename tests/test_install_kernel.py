"""Check the installer kernel's policy and simulate compilation without using disks."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
install = runpy.run_path(str(HERE.parent / "scripts/install-kernel.py"))
base = runpy.run_path(str(HERE / "test_live_kernel.py"))
validate, build = install["validate"], install["build"]
V12 = base["V12"]
CMD = (install["live"]["V12_CMD"] + " systemd.unit=graphical.target systemd.show_status=yes"
       " systemd.log_target=console systemd.log_color=0")
CONFIG = V12.replace(install["live"]["V12_CMD"], CMD)
CONFIG += "".join(f"CONFIG_{k}=y\n" for k in install["BUILTINS"] + install["SELECTED"]
                  if f"CONFIG_{k}=y\n" not in V12)


class InstallKernel(unittest.TestCase):
    def test_only_local_nvme_policy_changes(self):
        validate(CONFIG)
        allowed = {"CONFIG_PCI", "CONFIG_PCIE_QCOM", "CONFIG_BLK_DEV_NVME", "CONFIG_NVME_CORE"}
        self.assertEqual(allowed, {"CONFIG_" + k for k in install["EXCEPTIONS"]})
        for key in set(base["cfg"]["disabled"]) - allowed:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(CONFIG + key + "=y\n")
        for key in install["DISABLED"]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(CONFIG + f"CONFIG_{key}=y\n")
        for key in ("USB_STORAGE", "SCSI", "ATA", "MMC", "VIRTIO_BLK", "EFIVAR_FS", "DRM_MSM",
                    "NVME_MULTIPATH", "NVME_FABRICS", "VIRTIO_PCI", "USB_PCI"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(CONFIG + f"CONFIG_{key}=m\n")
        for mode in (False, True):
            with self.assertRaises(ValueError):
                install["live"]["validate"](CONFIG, live=mode)

    def test_firmware_model_identification(self):
        for key in ("EFI", "SYSFS", "DMI", "DMIID"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(CONFIG.replace(f"CONFIG_{key}=y\n", ""))

    def test_storage_and_desktop_dependencies(self):
        required = ("PCI", "PCI_MSI", "PCIE_QCOM", "PHY_QCOM_QMP_PCIE", "ARM_GIC_V3_ITS",
                    "ARM_SMMU_V3", "NVME_CORE", "BLK_DEV_NVME", "MSDOS_PARTITION", "EFI_PARTITION",
                    "EXT4_FS", "VFAT_FS", "NLS", "NLS_CODEPAGE_437", "NLS_ISO8859_1", "NLS_UTF8",
                    "CGROUPS", "NET", "UNIX", "TMPFS_XATTR", "DRM_EFIDRM", "DRM_KMS_HELPER",
                    "DRM_GEM_SHMEM_HELPER", "FB", "FB_DEVICE", "DRM_FBDEV_EMULATION",
                    "FRAMEBUFFER_CONSOLE", "INPUT_EVDEV", "I2C_HID_OF", "VT", "VT_CONSOLE",
                    "SYSVIPC", "UNIX98_PTYS", "CMDLINE_FORCE", "EFI_EARLYCON")
        for key in set(required).union(install["BUILTINS"], install["SELECTED"]):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(CONFIG.replace(f"CONFIG_{key}=y\n", f"CONFIG_{key}=m\n"))

    def test_command_line(self):
        self.assertEqual(CMD, install["INSTALL_CMD"])
        self.assertFalse({"ro", "rw"} & set(CMD.split()))
        self.assertNotIn("root=", CMD)
        for bad in (V12, base["LIVE"], CONFIG.replace("graphical.target", "multi-user.target"),
                    CONFIG.replace("keep_bootcon ", ""), CONFIG.replace("noruntime,", ""),
                    CONFIG.replace("rdinit=/init", "root=/dev/nvme0n1p2 ro"),
                    CONFIG.replace("console=tty0", "console=ttyAMA0"),
                    'CONFIG_CMDLINE="rw"\n' + CONFIG):
            with self.assertRaises(ValueError):
                validate(bad)

    def test_cached_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            src, out, obj = work / "linux-7.4", work / "out", work / "install-yoga-kernel"
            src.mkdir()
            (work / "linux-7.4.tar.xz").touch()
            original = out / "v12/v12.config"
            original.parent.mkdir(parents=True)
            record = work / "record.json"
            record.write_text(json.dumps({"sha256": {"v12.config": sha256(V12.encode()).hexdigest()}}))
            stage = out / "private"
            stage.mkdir()
            calls = []

            def fake_run(*args):
                config = obj / ".config"
                if args[0] == "bash":
                    self.assertEqual(args[1:4], (src / "scripts/config", "--file", config))
                    self.assertEqual(config.read_bytes(), V12.encode())
                    self.assertEqual(args[-3:], ("--set-str", "CMDLINE", CMD))
                    enabled = {key for flag, key in zip(args, args[1:]) if flag == "--enable"}
                    self.assertEqual(enabled, set(install["BUILTINS"]))
                    self.assertNotIn("VIRTIO_BLK", enabled)
                    return
                self.assertIn("O=" + str(obj), args)
                self.assertEqual(args[-2], "-j8")
                calls.append(args[-1])
                if args[-1] == "olddefconfig":
                    config.write_bytes(CONFIG.encode())
                if args[-1] == fault:
                    config.write_bytes((CONFIG + "CONFIG_USB_STORAGE=y\n").encode())
                if args[-1] == "Image":
                    dest = obj / "arch/arm64/boot/Image"
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    kernel = runpy.run_path(str(HERE / "test_iso.py"))["payloads"]()["EFI/BOOT/BOOTAA64.EFI"]
                    if fault != "stale":
                        kernel += (CMD + "\0").encode("utf-16le")
                    dest.write_bytes(kernel)

            context = dict(WORK=work, OUT=out, SRC=src, RECORD=record, run=fake_run)
            with patch.dict(build.__globals__, context), patch.dict(install["v1"], source=lambda: None), \
                    patch("os.cpu_count", return_value=32):
                original.write_bytes(CONFIG.encode())
                with self.assertRaisesRegex(ValueError, "hash mismatch"):
                    build(stage)
                self.assertFalse(obj.exists())
                original.write_bytes(V12.encode())
                for fault in ("olddefconfig", "Image", "stale"):
                    calls.clear()
                    with self.subTest(fault=fault), self.assertRaises(ValueError):
                        build(stage)
                    self.assertEqual(len(calls), 1 if fault == "olddefconfig" else 2)
                    self.assertFalse(list(stage.iterdir()))
                fault = None
                self.assertEqual(build(stage), stage / "Image")
                self.assertEqual((stage / "install.config").read_bytes(), CONFIG.encode())
                self.assertEqual(original.read_bytes(), V12.encode())
                with self.assertRaisesRegex(ValueError, "already exists"):
                    build(stage)


if __name__ == "__main__":
    unittest.main()
