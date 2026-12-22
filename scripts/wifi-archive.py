"""Build a diskless SGL desktop without unpacking the Yocto tarball onto the host."""
import gzip
from pathlib import Path
import posixpath
import runpy
import stat
import tarfile

HERE = Path(__file__).resolve().parent
live = runpy.run_path(str(HERE / "build-live.py"))
base, sha, check = (live[k] for k in ("base", "sha", "check"))
arc = base["arc"]
FWDIR = "usr/lib/firmware/"
REGDB = {FWDIR + "regulatory.db", FWDIR + "regulatory.db.p7s"}
UNIT = "usr/lib/systemd/system/NetworkManager.service"
WANT = "etc/systemd/system/multi-user.target.wants/NetworkManager.service"
REQUIRED = live["REQUIRED"] | {
    "usr/bin/nmcli", "usr/bin/nmtui", "usr/sbin/NetworkManager", "usr/bin/sgl-wifi",
    "usr/sbin/wpa_supplicant", UNIT, WANT, "usr/lib/systemd/system/wpa_supplicant.service",
    "usr/share/polkit-1/actions/org.freedesktop.NetworkManager.policy",
} | REGDB


def safe(name):
    name = name.removeprefix("./")
    check(all(s not in ("", ".", "..") for s in name.split("/"))
          and not any(c in name for c in "\n\r\0"), "Invalid desktop archive path")
    return name


def desktop(tar):
    tree = {}
    # Yocto emits hard links after the original. Give each name its own body,
    # as with v1.4. Never follow a symlink or extract on the build host.
    limit = 1536 * 1024**2
    with tarfile.open(tar, mode="r|gz") as src:
        for item in src:
            if item.name in (".", "./") and item.isdir():
                continue
            name = safe(item.name)
            check(len(tree) < 100000 and name not in tree, "Duplicate or excessive desktop entries")
            if item.isreg():
                check(0 <= item.size <= limit, "Oversized desktop member")
                body = src.extractfile(item).read()
                check(len(body) == item.size, "Short desktop member")
                kind = stat.S_IFREG
            elif item.isdir():
                kind, body = stat.S_IFDIR, b""
            elif item.issym():
                kind, body = stat.S_IFLNK, item.linkname.encode()
                check(body and b"\0" not in body, "Invalid desktop link")
            elif item.islnk():
                target = tree.get(safe(item.linkname))
                check(target and stat.S_ISREG(target[0]), "Unsafe hard link")
                kind, body = stat.S_IFREG, target[3]
            else:
                raise ValueError(f"Unexpected desktop member {name}")
            limit -= len(body)
            check(limit >= 0, "Oversized desktop")
            tree[name] = (kind | (item.mode & 0o7777), item.uid, item.gid, body)
    parents(tree)
    return tree


def parents(tree):
    for name in tree:
        parent = safe(name).rpartition("/")[0]
        check(not parent or (parent in tree and stat.S_ISDIR(tree[parent][0])),
              f"Missing or unsafe directory for {name}")


def resolve(tree, name):
    for _ in range(16):
        check(name in tree, f"Missing desktop file {name}")
        mode, _, _, body = tree[name]
        if stat.S_ISREG(mode):
            return name
        check(stat.S_ISLNK(mode), f"Expected file at {name}")
        name = posixpath.normpath(posixpath.join("/", posixpath.dirname(name),
                                                 body.decode())).lstrip("/")
        if name.startswith(("bin/", "sbin/", "lib/")):
            name = "usr/" + name
    raise ValueError("Desktop symlink loop")


def prepare(tree, firmware):
    for name in ("etc/fstab", live["TTY1"], live["SHUTDOWN"]):
        if name == live["TTY1"] and name not in tree:
            continue
        check(name in tree, f"Missing session file {name}")
        mode, uid, gid, data = tree.pop(name)
        data = live["session_file"](name, mode, data)
        if data is not None:
            tree[name] = (mode, uid, gid, data)
    check(tree["lib"][3] == b"usr/lib" and stat.S_ISLNK(tree["lib"][0]), "Expected usrmerge")
    check("usr/bin/sgl-wifi" not in tree, "Duplicate status command")
    tree["usr/bin/sgl-wifi"] = (0o100755, 0, 0, (HERE / "sgl-wifi").read_bytes())
    tree.setdefault(WANT, (0o120777, 0, 0, ("/" + UNIT).encode()))
    check(resolve(tree, WANT) == UNIT, "Wrong NetworkManager service")
    for path, data in firmware.items():
        check(path.startswith(FWDIR + "ath12k/WCN7850/hw2.0/") and path not in tree and data,
              "Unexpected or duplicate firmware")
        parts = safe(path).split("/")
        for end in range(3, len(parts)):
            tree.setdefault("/".join(parts[:end]), (0o40755, 0, 0, b""))
        tree[path] = (0o100644, 0, 0, data)
    parents(tree)
    return {path: tree[resolve(tree, path)][3] for path in REGDB | set(firmware)}


def build(tools, tar, firmware, output):
    tree = desktop(tar)
    early = prepare(tree, firmware)
    with output.open("xb") as raw, gzip.GzipFile(
            fileobj=raw, filename="", mode="wb", mtime=0, compresslevel=3) as dest:
        records = arc["scan"](tools, copy_to=dest)
        del records["init"]
        check(records["lib"][1] == sha(b"usr/lib"), "Tools lack usrmerge firmware path")

        def put(name, mode, body, uid=0, gid=0):
            arc["append"](dest, records, name, mode, body, uid=uid, gid=gid)

        put("init", 0o100755, (HERE / "wifi-init").read_bytes())
        for name, content in sorted(early.items()):
            check(content, f"Empty firmware input {name}")
            parts = name.split("/")
            for end in range(1, len(parts)):
                parent = "/".join(parts[:end])
                if parent not in records:
                    put(parent, 0o40755, b"")
                check(stat.S_ISDIR(int(records[parent][0][14:22], 16)), "Invalid firmware parent")
            put(name, 0o100644, content)
        put("live-root", 0o40755, b"")
        for name, (mode, uid, gid, data) in sorted(tree.items()):
            put("live-root/" + name, mode, data, uid, gid)
        checks = {resolve(tree, key) for key in REQUIRED | set(early)}
        manifest = "".join(f"{records['live-root/' + key][1]}  {key}\n" for key in sorted(checks))
        put("live-checksums", 0o100444, manifest.encode())
        put("TRAILER!!!", 0, b"")
        dest.write(bytes(-dest.tell() % 512))
    check(arc["scan"](output) == records, "Wi-Fi archive readback mismatch")
    for path in early:
        check(records[path][1] == records["live-root/" + resolve(tree, path)][1],
              f"Early firmware mismatch at {path}")
    return len(records)
