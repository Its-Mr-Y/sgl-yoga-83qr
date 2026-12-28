# Parsec client

Parsec's web app in Alpine's Chromium, run as `yoga`. Client only.

| File | Installed as |
| --- | --- |
| `parsec-launch` | `~/.local/bin/` (755) |
| `parsec.desktop` | `~/.local/share/applications/` |
| `extension/` | `~/.local/share/sgl-parsec-decoder/` |

Three things stopped it working on this laptop:

- The X server has no GLX, so Chromium needs `--use-angle=gl-egl` for WebGL.
- Chromium's graphics sandbox kills the `pwritev2` call musl makes, hence `--disable-gpu-sandbox`. Web pages stay sandboxed.
- Parsec asks for a hardware video decoder only. The extension asks for software decoding.

Choose the browser option when connecting. A short stream has been seen on the Yoga. Stability has not been verified.

The launcher prefers `~/.local/bin/sgl-desktop-alpine`, from the Xfce recovery script in pull request 2.
