# Unbundled cpio.gz with the existing rescue PID 1. The separate packaging
# step supplies either the interactive installer or the encrypted-root boot init.
require recipes-core/images/sgl-yoga-installer.bb

SUMMARY = "SGL LUKS2 installer and early unlock tools for the Yoga 83QR"
IMAGE_ROOTFS_SIZE = "98304"

# Scarthgap builds Argon2 into libcryptsetup. The lvm2 recipe's libdevmapper
# package includes dmsetup. Shared-library dependencies pull in OpenSSL and JSON-C.
PACKAGE_INSTALL:append = " cryptsetup libdevmapper"

ROOTFS_POSTPROCESS_COMMAND:append = " sgl_yoga_luks_check"
python sgl_yoga_luks_check() {
    import oe.path
    from pathlib import Path

    root = Path(d.getVar("IMAGE_ROOTFS"))
    def resolve(path):
        return Path(oe.path.realpath(str(path), str(root)))

    for tool in ("sbin/cryptsetup", "sbin/dmsetup", "bin/setsid", "bin/cttyhack",
                 "bin/stty", "bin/tty", "bin/mknod", "bin/login", "bin/passwd"):
        path = resolve(root / "usr" / tool)
        if not path.is_file() or not (path.stat().st_mode & 0o111):
            bb.fatal("Missing LUKS installer executable /usr/%s" % tool)
    for name in ("cryptsetup", "devmapper", "crypto", "json-c", "uuid", "blkid", "popt"):
        if not any(resolve(path).is_file() for path in (root / "usr/lib").glob("lib%s.so.*" % name)):
            bb.fatal("Missing LUKS runtime library lib%s" % name)
}
