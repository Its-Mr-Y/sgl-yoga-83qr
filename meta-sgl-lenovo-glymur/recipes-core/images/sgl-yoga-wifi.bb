# Use kas/yoga-83qr-wifi.yml. The external kernel and card firmware are separate.
require recipes-core/images/sgl-yoga-desktop.bb

SUMMARY = "Space Grade Linux Xfce desktop with Wi-Fi tools for the Yoga 83QR"
# The disk recipe turns off recommendations. Request the split clients, plugin,
# supplicant and policy service explicitly. BusyBox already provides IP and DNS tools.
IMAGE_INSTALL:append = " \
    networkmanager-daemon networkmanager-wifi networkmanager-nmcli networkmanager-nmtui \
    polkit wpa-supplicant wpa-supplicant-cli iw util-linux-rfkill wireless-regdb-static \
    ca-certificates ncurses-terminfo-base \
"

ROOTFS_POSTPROCESS_COMMAND:append = " sgl_yoga_wifi_check"
python sgl_yoga_wifi_check() {
    import oe.path
    from pathlib import Path

    root = Path(d.getVar("IMAGE_ROOTFS"))
    for path in ("usr/sbin/NetworkManager", "usr/bin/nmcli", "usr/bin/nmtui",
                 "usr/sbin/wpa_supplicant", "usr/sbin/wpa_cli", "usr/sbin/iw",
                 "usr/sbin/rfkill", "usr/sbin/ip", "usr/bin/nslookup", "usr/bin/ping",
                 "usr/lib/systemd/system/NetworkManager.service",
                 "usr/lib/systemd/system/wpa_supplicant.service",
                 "usr/share/polkit-1/actions/org.freedesktop.NetworkManager.policy",
                 "usr/lib/firmware/regulatory.db", "usr/lib/firmware/regulatory.db.p7s"):
        if not Path(oe.path.realpath(str(root / path), str(root))).is_file():
            bb.fatal("Missing Wi-Fi component /%s" % path)
    if not any(root.glob("usr/lib/NetworkManager/*/libnm-device-plugin-wifi.so")):
        bb.fatal("Missing NetworkManager Wi-Fi plugin")
}
