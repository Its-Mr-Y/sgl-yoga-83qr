# An installed graphical SGL system, separate from the USB initramfs.
require recipes-core/images/sgl-yoga-disk.bb

SUMMARY = "Space Grade Linux Xfce desktop for the 12-core Yoga 83QR"
SYSTEMD_DEFAULT_TARGET = "graphical.target"
IMAGE_ROOTFS_SIZE = "524288"
IMAGE_ROOTFS_EXTRA_SPACE = "65536"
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
    for name in ("Xorg", "xfce4-session", "xfce4-terminal", "startxfce4", "xfwm4", "xfce4-panel"):
        if not resolve("usr/bin/" + name).is_file():
            bb.fatal("Missing graphical executable %s" % name)
    for path in ("etc/pam.d/lxdm", "usr/lib/systemd/system/lxdm.service",
                 "usr/share/xsessions/xfce.desktop"):
        if not resolve(path).is_file():
            bb.fatal("Missing login component %s" % path)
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
}
