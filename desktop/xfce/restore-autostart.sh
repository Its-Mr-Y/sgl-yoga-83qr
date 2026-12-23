#!/bin/sh
# Run explicitly as yoga in the existing SGL Xfce session.
set -eu
umask 077
[ "$(id -un)" = yoga ] && [ "$HOME" = /home/yoga ] || exit 1
bin=$HOME/.local/bin
auto=$HOME/.config/autostart
base=/usr/local/bin/sgl-alpine
services="battery network quadrants superkey"
mkdir -p "$bin" "$HOME/.local/state/sgl"
backup=$(mktemp -d "$HOME/sgl-autostart.XXXXXX")
echo "Backup directory $backup"
for name in $services; do
    file=$auto/sgl-$name.desktop
    grep -Eq '^Exec=(/usr/local/bin/sgl-alpine|/home/yoga/\.local/bin/sgl-start) ' "$file" ||
        { echo "Unexpected Exec in $file" >&2; exit 1; }
    cp -p "$file" "$backup/"
done
for name in sgl-start sgl-desktop-alpine; do
    if [ -e "$bin/$name" ]; then cp -p "$bin/$name" "$backup/"; fi
done
grep -Fq -- '--bind "$HOME" "$HOME"' "$base" || exit 1
sed 's|--bind "$HOME" "$HOME"|--tmpfs /home --dir /home/yoga --bind "$HOME" "$HOME"|' \
    "$base" > "$backup/wrapper.new"
cat > "$backup/start.new" <<'END'
#!/bin/sh
name=$(basename "$1")
log="$HOME/.local/state/sgl/$name.log"

sleep 5

for attempt in 1 2 3 4 5; do
    echo "$(date) Starting $name (attempt $attempt)" >> "$log"
    /home/yoga/.local/bin/sgl-desktop-alpine "$@" >> "$log" 2>&1
    result=$?
    [ "$result" -eq 0 ] && exit 0
    echo "$(date) Exit code $result" >> "$log"
    sleep 5
done
END
sh -n "$backup/start.new"
sh -n "$backup/wrapper.new"
chmod 700 "$backup/"*.new
"$backup/wrapper.new" /usr/bin/python3 -c '
import gi, os, sys
sys.exit(0 if os.path.isdir("/home/yoga/.config/xfce4") and os.access("/home/yoga", os.W_OK) else 1)
'
mv "$backup/wrapper.new" "$bin/sgl-desktop-alpine"
mv "$backup/start.new" "$bin/sgl-start"
for name in $services; do
    sed -i 's|^Exec=/usr/local/bin/sgl-alpine |Exec=/home/yoga/.local/bin/sgl-start |' "$auto/sgl-$name.desktop"
done
echo "Ready for next login."
