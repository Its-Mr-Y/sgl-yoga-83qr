# Cosmic Blue workspaces on Yoga 83QR

The owner confirmed the GTK preview, clicking workspace numbers, global Alt+Tab, Alt+1–9 switching and Alt+Shift+1–9 movement on hardware. The preview uses GTK 3 and Wnck 3 in Alpine. The new login wrapper and combined installer have not been run on the Yoga. No QEMU test was performed.

## Enable at login

Run `sh desktop/xfce/install-workspaces.sh` as yoga in Xfce with the desktop Alpine wrapper installed and the original split panels. The installer checks Wnck and the existing layout and saves a backup. It leaves the preview and shortcuts alone. Log out without saving the preview in the session, then log back in.

The standalone dock window shows the active workspace and occupied workspaces, including minimized applications. Pinned and skip-tasklist windows are ignored. The top-left position is x=16, y=8. Only the original pager panel is taken out of the active list after the strip maps. The other three panels remain active. If the child exits while the supervisor is running, it attempts to restore the pager. See ~/.local/state/sgl/workspaces.log.

To undo, disable SGL Dynamic Workspaces in Session and Startup, log out and back in, then run `~/.local/bin/sgl-workspace-session --restore` if the original pager is missing.

## Reproduce the key settings only on a fresh copy of the same layout

Skip this on the working machine. Back up ~/.config/xfce4 first. These commands remove the duplicate Ctrl+Fn and Ctrl+Alt+keypad bindings for workspaces 1 through 9. Review existing customizations first.

```sh
xfconf-query -c xfwm4 -p /general/cycle_workspaces -n -t bool -s true
xfconf-query -c xfwm4 -p /general/cycle_hidden -n -t bool -s true
count=$(xfconf-query -c xfwm4 -p /general/workspace_count)
if [ "$count" -lt 9 ]; then
    xfconf-query -c xfwm4 -p /general/workspace_count -s 9
fi
key() { xfconf-query -c xfce4-keyboard-shortcuts "$@"; }
for i in 1 2 3 4 5 6 7 8 9; do
    key -p "/xfwm4/custom/<Primary>F$i" -r
    key -p "/xfwm4/custom/<Primary><Alt>KP_$i" -r
    key -p "/xfwm4/custom/<Alt>$i" -r
    key -p "/xfwm4/custom/<Shift><Alt>$i" -r
    key -p "/xfwm4/custom/<Alt>$i" -n -t string -s "workspace_${i}_key"
    key -p "/xfwm4/custom/<Shift><Alt>$i" -n -t string -s "move_window_workspace_${i}_key"
done
```

After login, move a terminal to 5 with Alt+Shift+5, switch to it with Alt+5, then use Alt+Tab to reach an application on another workspace. Close the last application on 5 and leave it to check that 5 disappears.
