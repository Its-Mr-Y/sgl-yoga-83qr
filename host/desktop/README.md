# Desktop setup

| File | Installed as |
| --- | --- |
| `sgl-alpine` | `/usr/local/bin/` (755). Runs an Alpine program as the desktop user |
| `sgl-quadrants`, `sgl-battery`, `sgl-superkey` | `/opt/alpine/usr/local/lib/sgl/` (755) |
| `sgl-*.desktop` | `/home/yoga/.config/autostart/` |

Needs `apk add network-manager-applet py3-xlib py3-gobject3 py3-cairo gtk+3.0 adwaita-icon-theme bubblewrap`.

Settings made with `xfconf-query` as `yoga`:

- `xfwm4`: `click_to_focus` false, `raise_on_focus` false, `focus_delay` 50, `workspace_count` 9, `wrap_windows` false.
- Keyboard shortcuts: Alt+1-9 switches workspace, Alt+Shift+1-9 moves the window, Super+arrows tiles.

`sgl-quadrants` tiles each workspace: one window is maximized, two split into halves, three give one half and two quarters, four give quarters. It rearranges only when a window opens, closes, is minimized or changes workspace. A fifth window is left where XFCE puts it.

It also reserves 40 pixels at the top of the screen for the floating panels.

`sgl-superkey` (autostart) opens or closes the application launcher on a tap of the Windows key.
