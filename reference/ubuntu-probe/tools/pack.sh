#!/bin/bash
set -euo pipefail
out=../Yoga-83QR-Live-arm64.iso
rm -f stage.iso
./xor -abort_on FAILURE -indev ubuntu.iso -outdev stage.iso -overwrite on -map changes / -uid 0 -gid 0 -boot_image any replay -commit -end >pack.log 2>&1
python3 ../tools/gpt.py
mv stage.iso "$out"
./xor -indev "$out" -report_el_torito plain -report_system_area plain > layout.log 2>&1
