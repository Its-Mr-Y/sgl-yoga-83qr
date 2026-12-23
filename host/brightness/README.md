# Brightness keys

| File | Installed as |
| --- | --- |
| `sgl-brightness` | `/usr/local/bin/` (755) |
| `90-sgl-backlight.rules` | `/etc/udev/rules.d/` |

Then bind the keys as the desktop user:

```sh
k=/commands/custom/XF86MonBrightness
xfconf-query -c xfce4-keyboard-shortcuts -p ${k}Down -n -t string -s "/usr/local/bin/sgl-brightness down"
xfconf-query -c xfce4-keyboard-shortcuts -p ${k}Up -n -t string -s "/usr/local/bin/sgl-brightness up"
```
