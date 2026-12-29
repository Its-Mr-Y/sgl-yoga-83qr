# Full-hardware encrypted Space Grade Linux workstation for the Yoga 83QR.
# Use with kas/yoga-83qr-hw-full.yml; the external kernel, DTB, EFI loader,
# and radio/SoC firmware remain outside BitBake and outside Git.
require recipes-core/images/sgl-yoga-luks-desktop.bb

SUMMARY = "Space Grade Linux full-hardware encrypted Xfce workstation for the Yoga 83QR"
IMAGE_INSTALL:append = " sgl-mission-check bluez5 alsa-utils"

ROOTFS_POSTPROCESS_COMMAND:append = " sgl_yoga_hw_full_check"
python sgl_yoga_hw_full_check() {
    import oe.path
    from pathlib import Path

    if not {"bluetooth", "alsa"}.issubset(d.getVar("DISTRO_FEATURES").split()):
        bb.fatal("Use kas/yoga-83qr-hw-full.yml for Bluetooth and ALSA support")
    root = Path(d.getVar("IMAGE_ROOTFS"))
    for path in ("usr/sbin/sgl-mission-check", "usr/bin/bluetoothctl", "usr/bin/aplay"):
        resolved = Path(oe.path.realpath(str(root / path), str(root)))
        if not resolved.is_file() or not (resolved.stat().st_mode & 0o111):
            bb.fatal("Missing full-hardware workstation component /%s" % path)
}
