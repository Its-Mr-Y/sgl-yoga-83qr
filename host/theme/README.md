# Cosmic blue theme

| File | Installed as |
| --- | --- |
| `gtk.css` | `/home/yoga/.config/gtk-3.0/gtk.css` |
| `make-theme` | `/opt/alpine/usr/local/lib/sgl/`. Run through `sgl-alpine` as `yoga`; writes the `Cosmic` window border theme and the wallpaper |

Settings made with `xfconf-query` as `yoga`:

- GTK theme `Adwaita-dark`, window theme `Cosmic`, button layout `|HMC`.
- Three panels: workspaces (`plugin-ids` 3 4 2, separators around the pager; the applications menu is left out), clock (12), status (5 11 6 10 14 13), each floating (`p=0`) with length 1. The bottom dock is left out of `/panels`.
- `adwaita-dark.css` goes to `~/.themes/Adwaita-dark/gtk-3.0/gtk.css`. SGL has no folder for that theme, so without it apps stay light.
- Window corners are rounded by 6 pixels and GTK scroll bars are thin and dim.
- Pager `miniature-view` false, so it shows only numbers. The task list is removed.
- Dark terminal colors in `~/.config/xfce4/terminal/terminalrc`.

The settings from before the theme are in `/home/yoga/.config/xfce4.bak-cosmic`.

`xfce4/` holds copies of the resulting settings: the `.xml` files belong in
`~/.config/xfce4/xfconf/xfce-perchannel-xml/` and `terminalrc` in `~/.config/xfce4/terminal/`.
Copy them while `yoga` is logged out. The list of known tray icons is removed from them.

The wallpaper shows the Space Grade Linux logo if `~/.local/share/backgrounds/sgl-logo.png` exists.
Make it from <https://spacelinux.org/wp-content/uploads/sites/14/2026/08/sgl_horizontal_white.svg> with
`rsvg-convert -w 620`. The logo belongs to its project and is not kept here.
