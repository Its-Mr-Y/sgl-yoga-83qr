# Space ROS / cFS / F Prime deterministic real-time workstation for the Yoga 83QR.
# Use with kas/yoga-83qr-spaceros-rt.yml; the external RT kernel, DTB/DTBO, EFI
# loader, and radio/SoC firmware remain outside BitBake and outside Git.
require recipes-core/images/sgl-yoga-hw-full.bb

SUMMARY = "Space Grade Linux Space ROS real-time workstation for the Yoga 83QR"
IMAGE_INSTALL:append = " util-linux python3-core"

ROOTFS_POSTPROCESS_COMMAND:append = " sgl_yoga_spaceros_rt_check"
python sgl_yoga_spaceros_rt_check() {
    import oe.path
    from pathlib import Path

    if "pam" not in d.getVar("DISTRO_FEATURES").split():
        bb.fatal("Space ROS RT workstation requires PAM limits support")
    root = Path(d.getVar("IMAGE_ROOTFS"))
    for path in ("usr/sbin/sgl-mission-check", "usr/bin/taskset", "usr/bin/chrt", "usr/bin/python3"):
        resolved = Path(oe.path.realpath(str(root / path), str(root)))
        if not resolved.is_file() or not (resolved.stat().st_mode & 0o111):
            bb.fatal("Missing Space ROS RT workstation component /%s" % path)
}
