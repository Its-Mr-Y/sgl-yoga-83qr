#!/bin/sh
# Explicit user install for the 83QR Cosmic Blue layout. Run from Xfce.
set -eu
umask 077
[ "$(id -un)" = yoga ] && [ "$HOME" = /home/yoga ] || exit 1
bin=$HOME/.local/bin
auto=$HOME/.config/autostart
app=$bin/sgl-workspace-strip
runner=$bin/sgl-workspace-session
entry=$auto/sgl-workspaces.desktop
state=$HOME/.local/state/sgl
mkdir -p "$state" "$auto"
[ -x "$bin/sgl-desktop-alpine" ] || { echo 'Restore the desktop Alpine wrapper first'; exit 1; }
ids() {
    xfconf-query -c xfce4-panel -p "$1" | awk '/^[0-9]+$/{printf "%s ",$1}'
}
case "$(ids /panels)" in
    '1 2 3 4 '|'2 3 4 ') ;;
    *) echo 'Unexpected panel layout. No changes.'; exit 1 ;;
esac
[ "$(ids /panels/panel-1/plugin-ids)" = '3 4 2 ' ] || exit 1
[ "$(xfconf-query -c xfce4-panel -p /plugins/plugin-4)" = pager ] || exit 1
backup=$(mktemp -d "$HOME/sgl-workspaces.XXXXXX")
echo "Backup: $backup"
cp -a "$HOME/.config/xfce4" "$backup/"
for file in "$entry" "$app" "$runner"; do
    if [ -e "$file" ]; then cp -p "$file" "$backup/"; fi
done
cat > "$backup/strip.new" <<'PY'
#!/usr/bin/python3
import gi
import sys
from pathlib import Path
gi.require_version("Gtk", "3.0")
gi.require_version("Wnck", "3.0")
from gi.repository import Gtk, Gdk, Wnck, GLib

screen = Wnck.Screen.get_default()
screen.force_update()
if "--check" in sys.argv:
    sys.exit(0 if screen.get_active_workspace() is not None else 1)

window = Gtk.Window()
window.set_title("SGL Workspaces")
window.set_decorated(False)
window.set_resizable(False)
window.set_accept_focus(False)
window.set_skip_taskbar_hint(True)
window.set_skip_pager_hint(True)
window.set_type_hint(Gdk.WindowTypeHint.DOCK)
window.set_keep_above(True)
window.stick()
window.move(16, 8)
css = Gtk.CssProvider()
css.load_from_data(b"""
window { background-color: #0b1226; }
box { background-color: #0b1226; padding: 3px 5px; }
button {
    background-image: none;
    background-color: #0f1730;
    color: #aabde5;
    border: none;
    border-radius: 6px;
    box-shadow: none;
    margin: 0 2px;
    padding: 2px 10px;
    min-height: 20px;
    min-width: 12px;
    font-family: Sans;
    font-size: 13px;
    font-weight: bold;
}
button:hover { background-color: #263e70; color: #ffffff; }
button.active { background-color: #4f86f7; color: #ffffff; }
""")
Gtk.StyleContext.add_provider_for_screen(
    Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
box = Gtk.Box(spacing=0)
window.add(box)
previous = None

def activate(button, workspace):
    workspace.activate(Gtk.get_current_event_time())

def refresh():
    global previous
    active = screen.get_active_workspace()
    if active is None:
        return True
    occupied = {}
    for w in screen.get_windows():
        if w.is_skip_tasklist() or w.is_pinned():
            continue
        ws = w.get_workspace()
        if ws is not None:
            n = ws.get_number()
            occupied[n] = occupied.get(n, 0) + 1
    current = active.get_number()
    state = (current, tuple(sorted(occupied.items())))
    if state == previous:
        return True
    for child in box.get_children():
        child.destroy()
    for n in sorted(set(occupied) | {current}):
        ws = screen.get_workspace(n)
        if ws is None:
            continue
        button = Gtk.Button(label=str(n + 1))
        button.set_can_focus(False)
        button.set_tooltip_text(f"Workspace {n+1} · {occupied.get(n, 0)} windows")
        if n == current:
            button.get_style_context().add_class("active")
        button.connect("clicked", activate, ws)
        box.pack_start(button, False, False, 0)
    window.show_all()
    window.resize(1, 1)
    previous = state
    return True

window.connect("destroy", Gtk.main_quit)
refresh()
GLib.timeout_add(300, refresh)
if len(sys.argv) == 2:
    def ready():
        if not window.get_mapped():
            return True
        Path(sys.argv[1]).touch()
        return False
    GLib.timeout_add(300, ready)
Gtk.main()
PY
cat > "$backup/session.new" <<'SH'
#!/bin/sh
set -u
bin=$HOME/.local/bin
state=$HOME/.local/state/sgl
exec >>"$state/workspaces.log" 2>&1
date
panel() { xfconf-query -c xfce4-panel -p /panels "$@"; }
layout() { panel | awk '/^[0-9]+$/{printf "%s ",$1}'; }
restore() {
    if [ "$(layout)" = '2 3 4 ' ]; then
        panel -t int -s 1 -t int -s 2 -t int -s 3 -t int -s 4
    fi
}
if [ "${1:-}" = --restore ]; then restore; exit; fi
sleep 5
tmp=$(mktemp -d "$state/strip.XXXXXX") || exit 1
trap 'rm -f "$tmp/ready"; rmdir "$tmp"' EXIT
"$bin/sgl-desktop-alpine" /usr/bin/python3 "$bin/sgl-workspace-strip" "$tmp/ready" &
pid=$!
for i in 1 2 3 4 5 6 7 8 9 10; do
    kill -0 "$pid" 2>/dev/null || break
    if [ -f "$tmp/ready" ]; then
        if [ "$(layout)" = '1 2 3 4 ' ] &&
           [ "$(xfconf-query -c xfce4-panel -p /plugins/plugin-4)" = pager ] &&
           [ "$(xfconf-query -c xfce4-panel -p /panels/panel-1/plugin-ids | awk '/^[0-9]+$/{printf "%s ",$1}')" = '3 4 2 ' ]; then
            panel -t int -s 2 -t int -s 3 -t int -s 4
        fi
        wait "$pid"
        restore
        exit
    fi
    sleep 1
done
kill "$pid" 2>/dev/null || :
restore
SH
chmod 700 "$backup/strip.new" "$backup/session.new"
sh -n "$backup/session.new"
"$bin/sgl-desktop-alpine" /usr/bin/python3 "$backup/strip.new" --check
mv "$backup/strip.new" "$app"
mv "$backup/session.new" "$runner"
cat > "$entry" <<'ENTRY'
[Desktop Entry]
Type=Application
Name=SGL Dynamic Workspaces
Exec=/home/yoga/.local/bin/sgl-workspace-session
OnlyShowIn=XFCE;
ENTRY
echo 'Installed for next Xfce login. Current preview and shortcuts left intact.'
