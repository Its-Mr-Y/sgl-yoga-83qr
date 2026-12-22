require recipes-core/images/sgl-yoga-wifi.bb

SUMMARY = "Yoga SGL Xfce with LUKS maintenance tools"
IMAGE_INSTALL:append = " cryptsetup libdevmapper"

ROOTFS_POSTPROCESS_COMMAND:append = " sgl_yoga_crypt_check"
python sgl_yoga_crypt_check() {
    from pathlib import Path
    root = Path(d.getVar("IMAGE_ROOTFS"))
    for tool in ("cryptsetup", "dmsetup"):
        path = root / "usr" / "sbin" / tool
        if not path.is_file() or not (path.stat().st_mode & 0o111):
            bb.fatal("Missing installed disk management program %s" % tool)
}
