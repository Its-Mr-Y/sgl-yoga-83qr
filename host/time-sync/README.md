# Time sync for the installed system

SGL ships no NTP client, and Linux cannot set the Yoga's PMIC clock. Without these files every boot starts at the image build date.

| File | Installed as |
| --- | --- |
| `sgl-time` | `/usr/local/sbin/sgl-time` (755) |
| `sgl-time-restore.service` | `/etc/systemd/system/` (644), enabled |
| `sgl-time-sync.service` | `/etc/systemd/system/` (644), started by the dispatcher |
| `50-sgl-time-sync` | `/etc/NetworkManager/dispatcher.d/` (755, owned by root) |

NetworkManager starts BusyBox `ntpd` from the Alpine tree in `/opt/alpine` when a connection comes up. After each sync `sgl-time` stores the difference between real time and the PMIC clock in `/var/lib/sgl-time/state`. The restore service applies it early in the next boot, before the network. If the PMIC clock was reset, the last sync time is used.

Installed on the Yoga on December 22, 2026. The first sync corrected 12 seconds, and a second server then agreed within 0.01 s. The dispatcher script was run by hand. A restart the same day verified both remaining steps: the date was restored during boot, and NetworkManager started the sync 11 seconds later. Shortly afterwards three servers put the clock within 0.4 s.

To remove: `systemctl disable --now sgl-time-restore.service`, `systemctl stop sgl-time-sync.service`, then delete the four files and `/var/lib/sgl-time` and run `systemctl daemon-reload`.
