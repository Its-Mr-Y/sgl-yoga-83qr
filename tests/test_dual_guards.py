"""Dual-boot guard checks. Only isolated functions run, with fake device tools."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
COMMON = (SCRIPTS / "dual-common").read_text(encoding="ascii")
INSTALL = (SCRIPTS / "dual-install").read_text(encoding="ascii")
SGL = "b5228af3-2ce4-48f6-9bf0-ed53d14883c1"
# Windows partition numbers are not in physical order. Recovery follows p5.
YOGA = {
    1: (2048, 921600, "c12a7328-f81f-11d2-ba4b-00a0c93ec93b", "efi"),
    2: (923648, 32768, "e3c9e316-0b5c-4db8-817d-f92df00215ae", "msr"),
    3: (956416, 1688156160, "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7", "data"),
    4: (1996312576, 4096000, "de94bba4-06d1-4d40-a16a-bfd50179d6ac", "recovery"),
    5: (1689112576, 268435456, SGL, "sgl_type"),
}


def function(source, name):
    start = source.index(name + "() {")
    return source[start:source.index("\n}", start) + 2] + "\n"


class DualContract(unittest.TestCase):
    def test_pinned_layout(self):
        layout = function(COMMON, "layout").split("yoga)")[1].split(";;")[0]
        self.assertIn('[ "$#" = 5 ]', function(COMMON, "layout"))
        for i, (start, size, guid, variable) in YOGA.items():
            self.assertIn(f"{variable}={guid}", COMMON)
            self.assertIn(f'partition_matches {i} {start} {size} "${variable}"', layout)
        self.assertIn("part=${prefix}5", function(COMMON, "select_disk"))
        self.assertIn("device=/dev/$part", function(COMMON, "select_disk"))
        self.assertIn('[ "$devno" = "$original_part" ]', function(COMMON, "same_target"))

    def test_no_disk_partitioning_or_esp_writes(self):
        code = COMMON + INSTALL
        self.assertNotRegex(code, r"\b(?:mkfs|wipefs|sgdisk|parted|efibootmgr)\b|/esp\b")
        self.assertEqual(re.findall(r'\bsfdisk\s+--[^)\n]+', code),
                         ['sfdisk --part-type "$disk" "$1"'])
        self.assertEqual(re.findall(r'\bof=(\S+)', code), ["/dev/null", '"$device"'])
        self.assertIn('mount -t ext4 -o ro,noload "$device"', function(COMMON, "boot_installed"))
        self.assertLess(COMMON.index("mount_matches ro && installed_root"), COMMON.index("permit_root && root_link"))
        main = INSTALL[INSTALL.index("purpose=install"):]
        gates = ["start\n", "fail root-hash", "yoga) offer", "same_target && empty_target",
                 "permit_root && empty_target", "\ncopy_desktop"]
        self.assertEqual([main.index(g) for g in gates], sorted(main.index(g) for g in gates))
        self.assertIn('vm) [ "$drive" = vda ]', main)
        self.assertIn('blockdev --setrw "$disk" && protect_windows && blockdev --setrw "$device"',
                      function(COMMON, "permit_root"))
        for name in ("protect_windows", "permit_root"):
            self.assertIn("for index in 1 2 3 4", function(COMMON, name))

    def test_consent(self):
        consent = function(INSTALL, "consent")
        self.assertIn('[ "$mode" = yoga ]', consent)
        self.assertIn("= 'RECOVERY READY'", consent)
        self.assertIn('token=$(cat "$proc/sys/kernel/random/uuid")', consent)
        self.assertIn('[ "$reply" = "INSTALL $part $token" ]', consent)
        self.assertIn("i|I) consent || fail", function(INSTALL, "offer"))


@unittest.skipUnless(os.name == "posix", "Requires POSIX sh")
class DualFixtures(unittest.TestCase):
    def run_mock(self, code, *args, answer=""):
        # Disable lookup of every external command before invoking any guard.
        return subprocess.run(["/bin/sh", "-c", "PATH=/nonexistent\n" + code, "fixture", *args],
                              input=answer, text=True, capture_output=True, timeout=5)

    def test_geometry_order_types_and_extra_partitions(self):
        code = """
node=$1; mode=yoga; prefix=mockp; part=mockp5; disk=fixture
match_node() { [ -d "$node/$1" ]; }
cat() { IFS= read -r line < "$1" && echo "$line"; }
tr() { IFS= read -r line && echo "$line"; }
sfdisk() {
    [ "$#" = 3 ] && [ "$1" = --part-type ] && [ "$2" = fixture ] || return 1
    cat "$node/mockp$3/type"
}
""" + f"sgl_type={SGL}\n" + function(COMMON, "partition_matches") + function(COMMON, "layout") + "layout\n"
        with tempfile.TemporaryDirectory() as tmp:
            def put(i, key, value):
                directory = Path(tmp) / f"mockp{i}"
                directory.mkdir(exist_ok=True)
                (directory / key).write_text(f"{value}\n")

            for i, (start, size, guid, _) in YOGA.items():
                for key, value in (("start", start), ("size", size), ("partition", i),
                                   ("type", guid), ("dev", f"1:{i}")):
                    put(i, key, value)
            self.assertEqual(self.run_mock(code, tmp).returncode, 0)
            for i, (start, size, guid, _) in YOGA.items():
                for key, value, wrong in (("start", start, start+1), ("size", size, size-1),
                                          ("partition", i, 4 if i == 5 else 5),
                                          ("type", guid, YOGA[3][2] if i == 5 else SGL)):
                    with self.subTest(partition=i, field=key):
                        put(i, key, wrong)
                        self.assertEqual(self.run_mock(code, tmp).returncode, 1)
                        put(i, key, value)
            put(6, "partition", 6)
            self.assertEqual(self.run_mock(code, tmp).returncode, 1)

    def test_refusal_wrong_target_stale_token_and_signature(self):
        code = """
mode=yoga; disk=fixture; device=mockp5; part=mockp5; proc=fixture
challenge=$1; probe_status=$2; error_kind=$3
cat() { [ "$1" = fixture/sys/kernel/random/uuid ] && echo "$challenge-rest"; }
lsblk() { :; }
dd() { [ "$1" = if=mockp5 ] && [ "$2" = of=/dev/null ] && [ "$error_kind" != unreadable ]; }
blkid() { if [ "$error_kind" = diagnostic ]; then echo 'I/O error' >&2; fi; return "$probe_status"; }
fail() { exit 41; }
stop() { exit 42; }
boot_installed() { exit 43; }
""" + "".join(function(INSTALL, name) for name in ("empty_target", "consent", "offer")) + "offer\n"
        good = "I\nRECOVERY READY\nINSTALL mockp5 a12b3456\n"
        for reply in ("", "P\n", "B\n", "I\n", "I\nyes\n", good.replace("mockp5", "mockp3"),
                      good.replace("a12b3456", "ffffffff"), good.replace("INSTALL", "ERASE"), good):
            with self.subTest(reply=reply):
                self.assertEqual(self.run_mock(code, "a12b3456", "2", answer=reply).returncode == 0,
                                 reply == good)
        self.assertEqual(self.run_mock(code, "deadbeef", "2", answer=good).returncode, 41)
        for status in ("0", "4", "8"):
            self.assertEqual(self.run_mock(code, "a12b3456", status, answer=good).returncode, 42)
        for error in ("unreadable", "diagnostic"):
            self.assertEqual(self.run_mock(code, "a12b3456", "2", error, answer=good).returncode, 42)
        self.assertEqual(self.run_mock(code, "a12b3456", "0", answer="B\n").returncode, 43)

    def test_windows_guards(self):
        code = """
prefix=mockp; disk=fixture; device=mockp5; broken=$1; changed=$2; count=0
same_target() { count=$((count+1)); [ "$count" != "$changed" ]; }
blockdev() {
    case "$1:$2" in
        --getro:fixture) echo 1 ;;
        --setrw:fixture|--setrw:mockp5) echo "$2" ;;
        --getro:mockp5) echo 0 ;;
        --setro:/dev/mockp[1-4]) echo "$2" ;;
        --getro:/dev/mockp[1-4]) if [ "$2" = "/dev/mockp$broken" ]; then echo 0; else echo 1; fi ;;
        *) exit 77 ;;
    esac
}
""" + function(COMMON, "protect_windows") + function(COMMON, "permit_root") + "permit_root\n"
        good = self.run_mock(code, "-", "-")
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertEqual(good.stdout.splitlines(),
                         ["fixture", "/dev/mockp1", "/dev/mockp2", "/dev/mockp3", "/dev/mockp4", "mockp5"])
        for index in range(1, 5):
            refusal = self.run_mock(code, str(index), "-")
            self.assertEqual(refusal.returncode, 1)
            self.assertNotIn("mockp5", refusal.stdout)
        for change in ("1", "2"):
            self.assertEqual(self.run_mock(code, "-", change).returncode, 1)
