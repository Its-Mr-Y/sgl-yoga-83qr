#!/bin/bash
# Build in a trusted, private directory on an Apple Silicon Mac with Command Line Tools.
set -euo pipefail
cd "$(dirname "$0")"
[ "$(uname -sm)" = 'Darwin arm64' ] || { echo 'This runner requires macOS arm64.'; exit 1; }
mkdir -p build; cd build
while read -r alg sum name url; do
    if [ ! -f "$name" ]; then
        curl -fLsS --retry 3 -o "$name.partial" "$url"
        printf '%s  %s\n' "$sum" "$name.partial" | shasum -a "$alg" -c -
        mv "$name.partial" "$name"
    else
        printf '%s  %s\n' "$sum" "$name" | shasum -a "$alg" -c -
    fi
done < ../tools/sources.lock
[ -x env/bin/python ] || python3 -m venv env
env/bin/python -m pip install 'zstandard==0.25.0' 'pycdlib==1.15.0'
if [ ! -x xor ]; then
    tar xf xorriso.tar.gz
    (cd xorriso-1.5.8 && ./configure --disable-shared && make -j4) >xorriso.log 2>&1
    ln -sf xorriso-1.5.8/xorriso/xorriso xor
fi
mkdir -p fw pkg
./xor -osirrox on -overwrite on -indev ubuntu.iso -extract /casper/initrd initrd -extract /md5sum.txt old.md5
for i in linux-image-*.deb linux-modules-*.deb; do tar xOf "$i" data.tar | tar xf - -C pkg; done
for i in linux-firmware-qualcomm-*.deb; do
    tar xOf "$i" data.tar.zst | env/bin/python -c 'import zstandard as z,sys; z.ZstdDecompressor().copy_stream(sys.stdin.buffer,sys.stdout.buffer)' | tar xf - -C fw
done
swiftc ../tools/VM.swift -o vm
codesign --force --sign - --entitlements ../tools/vm.plist vm
env/bin/python ../tools/archive.py
./vm dep.rd 'rdinit=/build-index panic=5' scratch.raw >dep.log 2>&1
grep INDEX_OK dep.log
env/bin/python ../tools/assemble.py
bash ../tools/pack.sh
env/bin/python ../tools/verify.py ../Yoga-83QR-Live-arm64.iso
