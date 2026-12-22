"""Check the optional wireless desktop without touching disks or a network."""
from pathlib import Path
import re
import runpy
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PROFILE = (ROOT / "kas/yoga-83qr-wifi.yml").read_text()
RECIPE = (ROOT / "meta-sgl-lenovo-glymur/recipes-core/images/sgl-yoga-wifi.bb").read_text()
hooks = runpy.run_path(str(ROOT / "tests/test_install_profiles.py"))


class WifiRecipeTests(unittest.TestCase):
    def test_graphical_profile_is_additive(self):
        self.assertIn("    - kas/yoga-83qr-desktop.yml", PROFILE)
        self.assertIn("target:\n  - sgl-yoga-wifi\n\n", PROFILE)
        self.assertIn('IMAGE_FSTYPES:pn-sgl-yoga-wifi = "ext4 tar.gz"', PROFILE)
        self.assertIn("require recipes-core/images/sgl-yoga-desktop.bb", RECIPE)
        self.assertNotIn("networkmanager", hooks["DESKTOP"])
        self.assertNotIn("linux-firmware", RECIPE)

    def test_network_services_and_split_packages(self):
        packages = re.search(r'IMAGE_INSTALL:append = "([^"]+)"', RECIPE).group(1).split()
        for name in ("networkmanager-daemon", "networkmanager-nmcli", "networkmanager-nmtui",
                     "networkmanager-wifi", "polkit", "iw", "wpa-supplicant",
                     "wpa-supplicant-cli", "util-linux-rfkill", "wireless-regdb-static"):
            self.assertIn(name, packages)
        self.assertNotIn("connman", packages)
        options = re.search(r'PACKAGECONFIG:pn-networkmanager = "([^"]+)"', PROFILE).group(1).split()
        for name in ("nmcli", "nmtui", "systemd", "wifi", "polkit", "man-resolv-conf"):
            self.assertIn(name, options)
        self.assertIn('NETWORKMANAGER_DHCP_DEFAULT:pn-networkmanager = "internal"', PROFILE)
        self.assertIn('NETWORKMANAGER_DNS_RC_MANAGER_DEFAULT:pn-networkmanager = "symlink"', PROFILE)

    def test_rejects_clients_without_plugin_or_supplicant(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("bin/nmcli", "bin/nmtui", "sbin/NetworkManager", "sbin/wpa_cli",
                         "sbin/wpa_supplicant", "sbin/iw", "sbin/rfkill", "sbin/ip",
                         "bin/nslookup", "bin/ping", "lib/systemd/system/NetworkManager.service",
                         "lib/systemd/system/wpa_supplicant.service",
                         "share/polkit-1/actions/org.freedesktop.NetworkManager.policy",
                         "lib/firmware/regulatory.db", "lib/firmware/regulatory.db.p7s"):
                hooks["fixture"](root, "usr/" + name)
            with self.assertRaisesRegex(ValueError, "Wi-Fi plugin"):
                hooks["run_hook"](RECIPE, root)
            hooks["fixture"](root, "usr/lib/NetworkManager/1.46.6/libnm-device-plugin-wifi.so")
            hooks["run_hook"](RECIPE, root)
            (root / "usr/sbin/wpa_supplicant").unlink()
            with self.assertRaises((FileNotFoundError, ValueError)):
                hooks["run_hook"](RECIPE, root)


if __name__ == "__main__":
    unittest.main()
