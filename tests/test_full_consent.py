"""v1.7 whole-SSD gates. Only isolated functions and disposable fixtures run."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

INIT = Path(__file__).resolve().parents[1] / "scripts/installer-init"
SCRIPT = INIT.read_text(encoding="ascii")
BYTES = 1_024_209_543_168
ROUTE = "/sys/devices/1b40000.pcie/pci0005:00/0005:01:00.0/nvme/nvme0/nvme0n1"


def function(name):
    start = SCRIPT.index(name + "() {")
    return SCRIPT[start:SCRIPT.index("\n}", start) + 2] + "\n"


class FullContract(unittest.TestCase):
    def test_guards_before_writing(self):
        self.assertIn("full=no\n", SCRIPT)
        main = function("main")
        gates = ["read_profile || fail", "board || fail", "verify_payload || fail",
                 "until select_disk", "authorize || fail", "writing=yes", "partition || fail"]
        self.assertEqual(sorted(map(main.index, gates)), list(map(main.index, gates)))
        authorize = function("authorize")
        self.assertIn("yoga) consent || return 1", authorize)
        self.assertEqual(authorize.count('[ "$identity" = "$original" ]'), 2)
        self.assertLess(authorize.index("yoga) consent"), authorize.index("blockdev --setrw"))
        self.assertIn(f'[ "$blocks" = {BYTES // 512} ]', function("select_disk"))
        self.assertIn('[ "$sector" = 512 ]', function("select_disk"))
        self.assertIn("128 GiB SGL reservation", function("consent"))
        self.assertIn("WSL", function("consent"))
        self.assertNotIn("blockdev", function("radio_status"))

    def test_account_and_vm(self):
        self.assertIn("shell=/usr/bin/bash", function("configure_account"))
        self.assertIn("setsid cttyhack chroot /target /usr/bin/passwd", function("set_password"))
        self.assertIn("verify_wifi || return 1", function("install_system"))
        dual = (INIT.parent / "dual-install").read_text()
        self.assertIn(function("configure_display"), dual)
        self.assertIn("configure_display || return 1", function("install_system"))
        vm = function("vm_graphics_check")
        self.assertIn('[ "$mode" = vm ] && [ "$drive" = vda ]', vm)
        self.assertIn("Environment=SGL_FULL_V17=$full", vm)
        self.assertLess(vm.index("is-active --quiet NetworkManager.service"), vm.index("GRAPHICAL-LOGIN"))


@unittest.skipUnless(os.name == "posix", "Requires a POSIX shell")
class FullFixtures(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def put(self, name, body):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        return path

    def run_guard(self, code, *args, answer=""):
        # No storage program, service manager or shutdown command can be looked up.
        prefix = "PATH=/nonexistent\nfull=yes\nmode=yoga\nsys=$1\nproc=$1\n"
        for name in ("cat", "cmp", "grep", "readlink", "tr"):
            prefix += f"{name}() {{ {shlex.quote(shutil.which(name))} \"$@\"; }}\n"
        return subprocess.run(["/bin/sh", "-c", prefix + code, "fixture", self.root, *args], cwd=self.root,
                              input=answer, text=True, capture_output=True, timeout=5)

    def test_profile_bytes_and_legacy_default(self):
        subprocess.run(["/bin/sh", "-n", INIT], check=True)
        # Shell functions have their own positional parameters. The fixture
        # root is preserved in $sys even inside the argument-free function.
        code = function("read_profile").replace("/sgl-full-v17", '"$sys"/sgl-full-v17')
        code += 'full=no\nread_profile && [ "$full" = "$2" ]\n'
        self.assertEqual(self.run_guard(code, "no").returncode, 0)
        for body in (b"", b"full-v17", b"full-v17\n\n", b"full-v17\n", b"full-v17\n\0"):
            marker = self.put("sgl-full-v17", body)
            with self.subTest(marker=body):
                self.assertEqual(self.run_guard(code, "yes").returncode == 0, body == b"full-v17\n")
        marker.unlink()
        marker.symlink_to("missing")
        self.assertNotEqual(self.run_guard(code, "no").returncode, 0)

    def test_board_and_extra_hosts(self):
        code = function("board") + "board\n"
        dt = Path("firmware/devicetree/base")
        self.put("class/dmi/id/product_name", b"83QR\n")
        self.put(dt / "compatible", b"lenovo,yoga-slim7x-gen11\0qcom,mahua\0")
        for cpu in range(12):
            (self.root / dt / f"cpus/cpu@{cpu}").mkdir(parents=True)
        soc = dt / "soc@0"
        for domain, host, phy in ((4, "1bf0000", "1bf6000"), (5, "1b40000", "1b50000"),
                                  (6, "1c00000", "1c06000"), (7, "1b80000", "1b90000")):
            self.put(soc / f"pcie@{host}/linux,pci-domain", domain.to_bytes(4, "big"))
            for part in (f"pcie@{host}", f"phy@{phy}"):
                self.put(soc / part / "status", b"okay\0" if domain < 6 else b"disabled\0")
        self.assertEqual(self.run_guard(code).returncode, 0)
        for name, bad in (("pcie@1bf0000/linux,pci-domain", b"\0\0\0\5"),
                          ("phy@1b50000/status", b"disabled\0"), ("pcie@1c00000/status", b"okay\0")):
            path = self.root / soc / name
            good = path.read_bytes()
            path.write_bytes(bad)
            self.assertNotEqual(self.run_guard(code).returncode, 0)
            path.write_bytes(good)
        self.put(soc / "pcie@1/linux,pci-domain", b"\0\0\0\1")
        self.assertNotEqual(self.run_guard(code).returncode, 0)

    def test_only_one_matching_target(self):
        code = """
fsblock=4096
rootbytes=1048576
route_fixture=$2
readlink() { echo "$route_fixture"; }
match_node() { :; }
idle() { :; }
""" + function("select_disk") + "select_disk\n"
        disk = Path("block/nvme0n1")
        for name, value in (("size", str(BYTES // 512)), ("queue/logical_block_size", "512"),
                            ("dev", "1:0"), ("diskseq", "12"), ("removable", "0")):
            self.put(disk / name, value.encode())
        self.put("class/nvme/nvme0/transport", b"pcie")
        self.put("class/nvme/nvme0/model", b"fixture")
        self.assertEqual(self.run_guard(code, ROUTE).returncode, 0)
        self.assertNotEqual(self.run_guard(code, ROUTE.replace("pci0005", "pci0004")).returncode, 0)
        for name, bad in (("size", b"2000409265"), ("queue/logical_block_size", b"4096"),
                          ("removable", b"1"), ("diskseq", b"")):
            path = self.root / disk / name
            good = path.read_bytes()
            path.write_bytes(bad)
            self.assertNotEqual(self.run_guard(code, ROUTE).returncode, 0)
            path.write_bytes(good)
        (self.root / "block/nvme1n1").mkdir()
        self.assertNotEqual(self.run_guard(code, ROUTE).returncode, 0)

    def test_physical_confirmation_and_radio_refresh(self):
        self.put("sys/kernel/random/uuid", b"abc12345-0000-0000-0000-000000000000\n")
        code = """
blocks=2000409264
drive=fixture
disk=fixture
model=mock
stop() { exit 1; }
lsblk() { :; }
""" + function("radio_status") + function("consent") + "consent\n"
        good = "I\nBACKUPS READY\nERASE fixture abc12345\n"
        for answer in ("", "P\n", "I\n", "I\nyes\n", good.replace("fixture", "wrong"),
                       good.replace("abc12345", "abc12346"), good):
            result = self.run_guard(code, answer=answer)
            self.assertEqual(result.returncode == 0, answer == good)
            self.assertIn("WCN7850 PCI present no", result.stdout)
        self.put("bus/pci/devices/card/vendor", b"0x17cb\n")
        self.put("bus/pci/devices/card/device", b"0x1107\n")
        (self.root / "bus/pci/devices/card/driver").mkdir()
        (self.root / "class/ieee80211/phy0").mkdir(parents=True)
        result = self.run_guard(code, answer="\nP\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout.count("WCN7850 PCI present yes   Driver bound yes   Wireless PHY yes"), 2)

    def test_wifi_root(self):
        code = function("verify_wifi").replace("/target/", "./target/") + "verify_wifi\n"
        for name in ("usr/bin/nmcli", "usr/bin/sgl-wifi", "usr/sbin/NetworkManager"):
            self.put("target/" + name, b"fixture").chmod(0o755)
        unit = "/usr/lib/systemd/system/NetworkManager.service"
        self.put("target" + unit, b"fixture")
        want = self.root / "target/etc/systemd/system/multi-user.target.wants/NetworkManager.service"
        want.parent.mkdir(parents=True)
        want.symlink_to(unit)
        for name in ("amss.bin", "board-2.bin", "m3.bin"):
            fw = self.put("target/usr/lib/firmware/ath12k/WCN7850/hw2.0/" + name, b"fixture")
        self.assertEqual(self.run_guard(code).returncode, 0)
        fw.write_bytes(b"")
        self.assertNotEqual(self.run_guard(code).returncode, 0)
        fw.write_bytes(b"fixture")
        want.unlink()
        want.symlink_to("/wrong.service")
        self.assertNotEqual(self.run_guard(code).returncode, 0)


if __name__ == "__main__":
    unittest.main()
