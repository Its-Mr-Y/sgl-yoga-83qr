"""Rehearse the RAM trial, encrypted install, and direct boot on one disposable VM disk.

Only the guest reads the passphrase. Never persist or print serial data, even
on failure. The installed ESP is read back without mounting guest storage.
"""
import errno
import os
from pathlib import Path
import re
import runpy
import secrets
import select
import subprocess as sp
import sys
import tempfile
import time


vm = runpy.run_path(str(Path(__file__).with_name("test-install-vm.py")))
require = vm["require"]
ROOT_OFFSET = 2099200 * 512
LUKS2 = b"LUKS\xba\xbe\x00\x02"
TIMEOUT = {"trial": 600, "install": 900, "disk": 600}
PROMPTS = ("entry", "verification")
FORMAT = ("entry", "verification", "entry")
DOWN = "reboot: Power down"
STEPS = {
    "trial": ("LUKS-TRIAL", *FORMAT, "LUKS-TRIAL-PASS", DOWN),
    "install": ("LUKS-FORMAT", *FORMAT, "LUKS-ROOT-VERIFIED", "INSTALL-PASS", DOWN),
    "disk": ("LUKS-UNLOCK", "entry", "LUKS-OPEN", "DISK-ROOT-PASS",
             "multi-user.target", "graphical.target", "NETWORKMANAGER-ACTIVE", "GRAPHICAL-LOGIN"),
}
PATTERNS = {
    "entry": rb"Enter passphrase(?: for [^:\r\n]{1,512})?:",
    "verification": rb"Verify passphrase:",
    DOWN: rb"reboot: Power down\b",
    "multi-user.target": vm["MARKERS"]["disk"][1],
    "graphical.target": vm["MARKERS"]["disk"][2],
}
for steps in STEPS.values():
    for step in steps:
        PATTERNS.setdefault(step, rb"SGL-83QR: " + re.escape(step.encode()) + rb"(?=[\r\n])")
EVENTS = tuple(PATTERNS)
EVENT = re.compile(b"|".join(b"(" + pattern + b")" for pattern in PATTERNS.values()), re.I)
# Preserve incomplete escape sequences until the next chunk and keep line boundaries.
CONTROL = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]|[\x00-\x09\x0b\x0c\x0e-\x1a\x1c-\x1f\x7f]")
FAIL_STAGES = ("luks-format", "luks-header", "luks-open", "luks-mapping", "trial-tmpfs",
               "trial-mount", "trial-guard", "trial-allocate", "trial-cryptsetup", "trial-readback",
               "trial-write", "trial-read", "trial-finish", "partition", "installation",
               "mapper", "terminal", "payload", "board", "mapper-control", "selection", "luks2",
               "printk-read", "printk-level", "printk-set", "printk-restore", "tty-state", "tty-echo",
               "tty-restore", "unlock", "mapping", "read-only", "identity", "root-link", "read-write", "recheck")
KNOWN_FAILURE = re.compile(rb"SGL-83QR: (?:DISK|INSTALL)-FAIL (" +
                           b"|".join(k.encode() for k in FAIL_STAGES) + rb")(?=[\r\n])")


class Console:
    """Advance only on expected serial events, including prompts without LF."""

    def __init__(self, phase):
        self.phase = phase
        self.steps = iter(STEPS[phase])
        self.waiting = next(self.steps)
        self.pending = b""

    def feed(self, data, phrase):
        serial = CONTROL.sub(b"", self.pending + data)
        require(phrase not in serial, "Guest terminal unexpectedly echoed input")
        if vm["FAILURE"].search(serial):
            reason = KNOWN_FAILURE.search(serial)
            name = reason[1].decode("ascii") if reason else "unclassified"
            raise ValueError(f"{self.phase} guest failure ({name}) before {self.waiting}")
        answer = False
        consumed = 0
        for event in EVENT.finditer(serial):
            name = EVENTS[event.lastindex - 1]
            require(not answer and name == self.waiting,
                    f"Unexpected {self.phase} event {name} while waiting for {self.waiting}")
            self.waiting = next(self.steps, None)
            answer = name in PROMPTS
            consumed = event.end()
        self.pending = serial[consumed:][-4096:]
        return answer


def command(phase, kernel, initrd, devices):
    require(phase in STEPS, "Invalid LUKS VM phase")
    mode = "disk" if phase == "disk" else "install"
    args = vm["command"](mode, kernel, initrd, devices)
    if phase == "trial":
        args[args.index("-append") + 1] += " sgl_virt_luks_trial"
    return args


def boot(directory, phase, kernel, initrd, devices, phrase):
    args = command(phase, kernel, initrd, devices)
    console = Console(phase)
    print("Isolated LUKS2 VM", phase, flush=True)
    with sp.Popen(args, cwd=directory, stdin=sp.PIPE, stdout=sp.PIPE,
                  stderr=sp.STDOUT, bufsize=0) as proc:
        try:
            start = last = time.monotonic()
            end = start + TIMEOUT[phase]
            os.set_blocking(proc.stdin.fileno(), False)
            while True:
                now = time.monotonic()
                require(now < end, f"{phase} timed out waiting for {console.waiting or 'shutdown'}")
                if now - last >= 20:
                    print(f"VM {phase} +{int(now-start)}s waiting for {console.waiting or 'shutdown'}",
                          flush=True)
                    last = now
                if not select.select([proc.stdout], [], [], min(1, end-now))[0]:
                    continue
                data = os.read(proc.stdout.fileno(), 65536)
                if not data:
                    break
                if console.feed(data, phrase):
                    # cryptsetup prints the prompt immediately before TCSAFLUSH.
                    # Give the emulated terminal time to finish switching modes.
                    time.sleep(0.4)
                    require(proc.poll() is None and
                            os.write(proc.stdin.fileno(), phrase + b"\n") == len(phrase) + 1,
                            "Guest input unavailable")
                if phase == "disk" and console.waiting is None:
                    break
            require(console.waiting is None, f"Missing {phase} milestone {console.waiting}")
            if phase != "disk":
                require(proc.wait(timeout=10) == 0, f"{phase} guest did not exit cleanly")
        except (OSError, sp.TimeoutExpired):
            raise ValueError(f"Serial I/O or shutdown failed in {phase}") from None
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except sp.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
    print("PASS", phase, flush=True)


def check_blank(disk):
    """Skip sparse holes when supported. Otherwise compare every byte."""
    with disk.open("rb", buffering=0) as stream:
        if hasattr(os, "SEEK_DATA"):
            try:
                os.lseek(stream.fileno(), 0, os.SEEK_DATA)
            except OSError as exc:
                if exc.errno == errno.ENXIO:
                    return  # The entire virtual disk is still one hole.
                stream.seek(0)
        zeros = bytes(1024**2)
        for block in iter(lambda: stream.read(len(zeros)), b""):
            require(block == zeros[:len(block)], "RAM trial changed the virtual disk")


def rehearse(stage: Path, kernel: Path, initrd: Path):
    """Use one fresh phrase for this isolated rehearsal. Return only fixed labels and hashes."""
    require(sys.platform == "linux" and os.geteuid() != 0, "Use a regular Linux account")
    stage, kernel, initrd = map(Path, (stage, kernel, initrd))
    require(stage.is_absolute() and stage.is_dir() and not stage.is_symlink(),
            "Expected an absolute staging directory")
    expected = {"SGL.EFI": vm["sha"](kernel), "INITRD.GZ": vm["sha"](stage / "installed.cpio.gz")}
    installer_sha = vm["sha"](initrd)
    devices = vm["supported_devices"]()
    with tempfile.TemporaryDirectory(prefix="luks-vm-", dir=stage) as tmp:
        directory = Path(tmp)
        disk = directory / vm["DISK"]
        with disk.open("xb") as out:
            out.truncate(vm["DISK_BYTES"])
        identity = vm["disk_identity"](disk)
        phrase = secrets.token_hex(24).encode("ascii")

        def verify_disk():
            require(vm["disk_identity"](disk) == identity, "Virtual disk changed identity")

        boot(directory, "trial", kernel, initrd, devices, phrase)
        verify_disk()
        check_blank(disk)
        boot(directory, "install", kernel, initrd, devices, phrase)
        verify_disk()
        with disk.open("rb") as stream:
            stream.seek(ROOT_OFFSET)
            require(stream.read(8) == LUKS2, "Missing LUKS2 header on virtual partition 2")
        image, ram = vm["readback"](directory, expected)
        verify_disk()
        boot(directory, "disk", image, ram, devices, phrase)
        verify_disk()
    markers = [*STEPS["trial"], "TRIAL-DISK-BLANK", *STEPS["install"],
               "LUKS2-HEADER", "ESP-READBACK-PASS", *STEPS["disk"]]
    return {"sha256": {"installer_initrd": installer_sha, **expected},
            "markers": [label for label in markers if label not in PROMPTS]}
