"""Fetch the WCN7850 hw2.0 files for the local Yoga radio trial.

Only use unmodified linux-firmware files with the matching Qualcomm chipset.
Cache outside Git. Preserve the firmware notice and the WHENCE-listed license
alongside the binaries on both the pre-switch root and the desktop.
"""
import base64
import hashlib
import http.client
from pathlib import Path
import struct
import tempfile
from urllib.request import urlopen


# linux-firmware.git, 2026-12-04. File lengths and Git object IDs at this
# exact revision. In particular, do not use the ncm865 subdirectory.
REVISION = "e08b01ffbcfea57ec1ce97ed20f11520cc09a906"
DIRECTORY = "ath12k/WCN7850/hw2.0"
LICENSE = "LICENSE.QualcommAtheros_ath10k"
FILES = {
    LICENSE: (2713, "c68935c11adf858abd0de3bbf7a2f53d0be33699"),
    "Notice.txt": (142991, "879942146b4ba57bae3378f0cf06379a7d501186"),
    "amss.bin": (6090816, "410bc9b9dcbd2bdad40c5e828485cbf0cca44054"),
    "m3.bin": (299660, "cfd5c6cdd82c52a14aafd9eda76b4cc0f3a4dabc"),
    "board-2.bin": (3055432, "bee90737d0dc8cb8a4ab48a26b242ae3ce7ef807"),
}
BOARD = (b"bus=pci,vendor=17cb,device=1107,subsystem-vendor=17aa,"
         b"subsystem-device=e0e9,qmi-chip-id=2,qmi-board-id=255")


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def elements(data):
    """Read aligned little-endian ath12k board API 2 elements."""
    pos = 0
    while pos < len(data):
        check(len(data) - pos >= 8, "Truncated board IE header")
        kind, size = struct.unpack_from("<II", data, pos)
        pos += 8
        end = pos + size
        aligned = (end + 3) & ~3
        check(size and aligned <= len(data), "Invalid board IE length")
        yield kind, data[pos:end]
        pos = aligned


def check_boards(data):
    """Require real calibration data for the exact PCI ID without a variant.

    The driver tries an optional platform variant, then the full unqualified
    PCI key. Only regulatory data may fall back to the bus alone. The QMI IDs
    are expectations for this table, not overrides of the actual hardware.
    """
    check(data.startswith(b"QCA-ATH12K-BOARD\0"), "Missing ath12k board API 2 magic")
    names = {0: set(), 1: set()}
    for kind, body in elements(memoryview(data)[20:]):
        if kind not in names:
            continue
        pending = []
        for tag, value in elements(body):
            if tag == 0:
                pending.append(bytes(value))
            elif tag == 1:
                check(pending, "Missing board or regulatory name")
                names[kind].update(pending)
                pending = []
        check(not pending, "Name without board or regulatory data")
    check(BOARD in names[0], "Missing Lenovo 17aa:e0e9 calibration fallback for QMI 2/255")
    check(b"bus=pci" in names[1], "Missing ath12k PCI regulatory data")
    return sorted(name.decode("ascii") for name in names[0] if name.startswith(BOARD + b",variant="))


def verify(name, data):
    size, expected = FILES[name]
    check(len(data) == size, f"Wrong size for {name}")
    blob = hashlib.sha1(f"blob {size}\0".encode() + data, usedforsecurity=False)
    check(blob.hexdigest() == expected, f"Unexpected upstream Git blob for {name}")
    if name == "board-2.bin":
        check_boards(data)
    return data


def download(name):
    source = ("LICENSES" if name == LICENSE else DIRECTORY) + "/" + name
    size = FILES[name][0]
    # Prefer the upstream and kernel.org mirrors. All hosts must provide the
    # same pinned file bytes. A login page or partial body is never cached.
    endpoints = (
        (f"https://gitlab.com/kernel-firmware/linux-firmware/-/raw/{REVISION}/{source}", False),
        ("https://kernel.googlesource.com/pub/scm/linux/kernel/git/firmware/"
         f"linux-firmware/+/{REVISION}/{source}?format=TEXT", True),
        (f"https://raw.githubusercontent.com/CirrusLogic/linux-firmware/{REVISION}/{source}", False),
    )
    failures = []
    for url, encoded in endpoints:
        try:
            with urlopen(url, timeout=45) as response:
                check(response.geturl().startswith("https://"), "Expected an HTTPS response")
                limit = size * 2 if encoded else size
                data = response.read(limit + 1)
                check(len(data) <= limit, "Oversized response")
            if encoded:
                data = base64.b64decode(b"".join(data.split()), validate=True)
            return verify(name, data)
        except (OSError, ValueError, http.client.HTTPException) as exc:
            failures.append(type(exc).__name__)
    raise ValueError(f"Could not verify {name} from linux-firmware ({', '.join(failures)})")


def fetch(cache_dir):
    """Return usrmerge-relative file paths and verified firmware contents."""
    cache = Path(cache_dir) / ("wcn7850-" + REVISION)
    cache.mkdir(parents=True, exist_ok=True)
    check(not cache.is_symlink(), "Expected a real firmware cache directory")
    files = {}
    for name, (size, _) in FILES.items():
        path = cache / name
        check(not path.is_symlink(), "Unexpected firmware cache symlink")
        if not path.exists():
            print(f"Fetching pinned WCN7850 {name}", flush=True)
            data = download(name)
            with tempfile.TemporaryDirectory(dir=cache) as tmp:
                staged = Path(tmp) / name
                staged.write_bytes(data)
                verify(name, staged.read_bytes())
                staged.replace(path)
        check(path.is_file() and path.stat().st_size == size, f"Invalid cache file {name}")
        files[f"usr/lib/firmware/{DIRECTORY}/{name}"] = verify(name, path.read_bytes())
    print("WCN7850 files verified. Board table includes Lenovo 17aa:e0e9 for QMI 2/255.", flush=True)
    return files
