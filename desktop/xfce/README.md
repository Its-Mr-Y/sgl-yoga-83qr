# Yoga 83QR Xfce recovery

On December 23, 2026 the owner confirmed that the dock and autohide, battery and network indicators, automatic tiling, and Windows key launcher worked after reboot on the physical Yoga. The commands were applied manually. The combined recovery script has not been run on hardware or in QEMU. No action is needed on a working desktop.

## Restore the four login services

Use only on the existing SGL installation as yoga. This assumes the original four sgl-*.desktop files, /opt/alpine with Python, GI, nm-applet and the SGL helper scripts, and the system sgl-alpine wrapper with the optional resolv.conf bind. The script preserves each desktop entry's program arguments.

At login Bubblewrap failed to create /home/yoga on the read-only Alpine root. Retrying alone failed. The desktop copy of the wrapper mounts a temporary /home inside Bubblewrap and creates the mount point before binding the real writable home. The system wrapper remains unchanged.

From the repository root in Xfce run:

```sh
sh desktop/xfce/restore-autostart.sh
```

Save the printed backup path. The script checks GTK bindings and home access before switching the launchers. At next login each service waits five seconds and makes up to five attempts on failure. Check ~/.local/state/sgl/python3.log for the three Python helpers and nm-applet.log in the same directory for networking.

To undo, copy the four backed-up .desktop files to ~/.config/autostart/ and any saved wrappers to ~/.local/bin/. If the wrappers were absent before recovery, the restored original entries bypass them. Log out and back in.

## Restore the dock separately

Check the current layout first:

```sh
xfconf-query -c xfce4-panel -p /panels
xfconf-query -c xfce4-panel -p /panels/panel-2/plugin-ids
```

Only use the following commands for the original split top panels 1, 3 and 4 with dock 2 still configured with plugin IDs 15 through 22. This replaces the active panel list. Back up ~/.config/xfce4 first.

```sh
xfconf-query -c xfce4-panel -p /panels -t int -s 1 -t int -s 2 -t int -s 3 -t int -s 4
dock_setting() {
    xfconf-query -c xfce4-panel -p "/panels/panel-2/$1" -s "$2"
}
dock_setting position 'p=10;x=0;y=0'
dock_setting position-locked true
dock_setting size 48
dock_setting length 1
dock_setting autohide-behavior 2
xfce4-panel -r
```

After reboot, move the pointer to the bottom edge and away again. Check both tray icons, open two windows to test tiling, tap the Windows key and switch workspaces with Alt+1 and Alt+2.
