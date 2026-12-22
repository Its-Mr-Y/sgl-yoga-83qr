# Remote access with Tailscale and Moonlight

Both come from Alpine (`apk add tailscale moonlight-qt bubblewrap mesa-dri-gallium font-dejavu`) and run on SGL.

| File | Installed as |
| --- | --- |
| `tailscale` | `/usr/local/bin/` (755) |
| `tailscaled.service` | `/etc/systemd/system/`, **not** enabled |
| `sgl-moonlight` | `/usr/local/bin/` (755) |
| `moonlight.desktop` | `/home/yoga/.local/share/applications/` |

Also needed: `ln -s /opt/alpine/lib/ld-musl-aarch64.so.1 /lib/ld-musl-aarch64.so.1`. Starting `tailscaled` through the loader by hand crashes with a bus error.

## Sign in

Some networks block Tailscale. Use one that allows it.

```sh
systemctl enable --now tailscaled
tailscale up --netfilter-mode=off --accept-dns=false
```

The kernel has no firewall support or policy routing. Tailscale uses the main routing table, adds no firewall rules, and tunnels no IPv6. With `--accept-dns=false`, use the PC's Tailscale IP address rather than its name.

## Limits

No GPU driver: Moonlight decodes on the CPU, and H.264 worked in its startup test. No sound driver: there is no audio on the Yoga.
