# Console messages and kernel error bubbles

The kernel's forced command line keeps the EFI boot console (`earlycon=efifb keep_bootcon`), which draws kernel messages over the desktop.

| File | Installed as |
| --- | --- |
| `90-sgl-console.conf` | `/etc/sysctl.d/` |
| `sgl-console.conf` | `/etc/tmpfiles.d/` |
| `sgl-kerrors` | `/usr/local/bin/` (755) |
| `sgl-kerrors.service` | `/etc/systemd/user/`, enabled for `yoga` only |

Only emergencies and panics reach the screen. `dmesg` and the journal keep everything.

`sgl-kerrors` shows new kernel errors as a bubble, at most one a minute. The bubbles are 80% opaque through `xfconf-query -c xfce4-notifyd -p /initial-opacity`, which applies to **all** XFCE notifications.

To remove: run `systemctl --user disable --now sgl-kerrors` as `yoga`, delete the four files, reset `/initial-opacity` and restart.
