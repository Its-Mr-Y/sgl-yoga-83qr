# Additive wireless and BlueZ Bluetooth package set for the Lenovo Yoga 83QR.
# Include via `require recipes-core/images/sgl-yoga-wireless-bt.inc` in graphical
# SGL image recipes, or pair with kas/yoga-83qr-wireless.yml. Proprietary WCN7850
# ath12k/qca firmware blobs remain external (never bundled via linux-firmware).

IMAGE_INSTALL:append = " \
    bluez5 \
    bluez5-noinst-tools \
    util-linux-rfkill \
    iw \
    wireless-regdb-static \
"

ROOTFS_POSTPROCESS_COMMAND:append = " sgl_yoga_wireless_bt_check"
python sgl_yoga_wireless_bt_check() {
    import oe.path
    from pathlib import Path

    root = Path(d.getVar("IMAGE_ROOTFS"))

    def has_file(rel):
        target = root / rel
        if not target.exists() and not target.is_symlink():
            return False
        return Path(oe.path.realpath(str(target), str(root))).is_file()

    for path in (
        "usr/bin/bluetoothctl",
        "usr/sbin/rfkill",
        "usr/sbin/iw",
        "usr/lib/systemd/system/bluetooth.service",
        "usr/lib/firmware/regulatory.db",
        "usr/lib/firmware/regulatory.db.p7s",
    ):
        if not has_file(path):
            bb.fatal("Missing wireless/Bluetooth component /%s" % path)

    if not any(has_file(p) for p in ("usr/libexec/bluetooth/bluetoothd", "usr/sbin/bluetoothd")):
        bb.fatal("Missing BlueZ daemon binary (bluetoothd)")

    if not any(has_file(p) for p in ("usr/share/dbus-1/system.d/bluetooth.conf", "etc/dbus-1/system.d/bluetooth.conf")):
        bb.fatal("Missing BlueZ D-Bus policy (bluetooth.conf)")
}
