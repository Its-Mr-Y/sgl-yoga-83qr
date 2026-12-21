# An installed graphical SGL system, separate from the USB initramfs.
require recipes-core/images/sgl-yoga-disk.bb

SUMMARY = "Space Grade Linux Xfce desktop for the 12-core Yoga 83QR"
SYSTEMD_DEFAULT_TARGET = "graphical.target"
IMAGE_ROOTFS_SIZE = "524288"
IMAGE_ROOTFS_EXTRA_SPACE = "65536"
# Keep the filesystem usable with both 512-byte and 4 KiB logical sectors.
EXTRA_IMAGECMD:ext4:append = " -b 4096"
IMAGE_INSTALL:append = " \
    packagegroup-core-x11 packagegroup-xfce-base xfce4-appfinder \
    lxdm dbus-x11 bash adwaita-icon-theme hicolor-icon-theme liberation-fonts \
    pam-plugin-env pam-plugin-unix pam-plugin-limits pam-plugin-nologin \
"

ROOTFS_POSTPROCESS_COMMAND:append = " sgl_yoga_desktop_prepare"
python sgl_yoga_desktop_prepare() {
    import os
    import oe.path
    from pathlib import Path
    root = Path(d.getVar("IMAGE_ROOTFS"))
    def resolve(path):
        return Path(oe.path.realpath(str(root / path), str(root)))
    if not {"x11", "pam", "systemd"}.issubset(d.getVar("DISTRO_FEATURES").split()):
        bb.fatal("Use the graphical Yoga profile")
    for name in ("Xorg", "xfce4-session", "xfce4-terminal", "startxfce4", "xfwm4", "xfce4-panel", "bash"):
        if not resolve("usr/bin/" + name).is_file():
            bb.fatal("Missing graphical executable %s" % name)
    for path in ("etc/pam.d/lxdm", "usr/lib/systemd/system/lxdm.service",
                 "usr/share/xsessions/xfce.desktop"):
        if not resolve(path).is_file():
            bb.fatal("Missing login component %s" % path)
    if (os.readlink(root / "sbin") != "usr/sbin" or
            os.readlink(root / "usr/sbin/init") != "../lib/systemd/systemd"):
        bb.fatal("Unexpected installed init symlink chain")
    for name in ("passwd", "group"):
        if any(row.startswith("yoga:") for row in resolve("etc/" + name).read_text().splitlines()):
            bb.fatal("The local setup account name is already in use")
    settings = resolve("etc/lxdm/lxdm.conf")
    lines = settings.read_text().splitlines()
    lines = [line for line in lines if not line.strip().startswith(("session=", "autologin=", "skip_password="))]
    lines.insert(lines.index("[base]") + 1, "session=/usr/bin/startxfce4")
    settings.write_text("\n".join(lines) + "\n")
    # Use the firmware display with software drawing until the GPU is validated.
    conf = root / "etc/X11/xorg.conf.d"
    conf.mkdir(parents=True, exist_ok=True)
    (conf / "20-yoga.conf").write_text(
        'Section "Device"\n    Identifier "Yoga Display"\n    Driver "modesetting"\n'
        '    Option "AccelMethod" "none"\n    Option "SWcursor" "true"\nEndSection\n')
    unit = root / "etc/systemd/system/display-manager.service"
    unit.parent.mkdir(parents=True, exist_ok=True)
    if not os.path.lexists(unit):
        unit.symlink_to("../../../usr/lib/systemd/system/lxdm.service")
    if resolve("etc/systemd/system/display-manager.service") != resolve("usr/lib/systemd/system/lxdm.service"):
        bb.fatal("Wrong display manager")
    # LXDM declares Conflicts=getty@tty1.service. Keep one fallback login on tty2.
    wants = unit.parent / "getty.target.wants"
    console = wants / "getty@tty1.service"
    fallback = wants / "getty@tty2.service"
    template = resolve("usr/lib/systemd/system/getty@.service")
    if not console.is_symlink() or resolve(str(console.relative_to(root))) != template:
        bb.fatal("Unexpected tty1 login service")
    if not os.path.lexists(fallback):
        fallback.symlink_to(os.path.relpath(template, wants))
    if not fallback.is_symlink() or resolve(str(fallback.relative_to(root))) != template:
        bb.fatal("Unexpected tty2 login service")
    console.unlink()
}
