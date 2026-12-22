"""Exercise real boot archive checks using only synthetic bytes and source text."""
import gzip
import io
import os
from pathlib import Path
import runpy
import subprocess
import unittest

HERE = Path(__file__).resolve().parents[1] / "scripts"
media = runpy.run_path(str(HERE / "luks-archive.py"))
root = media["root"]
init = (HERE / "luks-disk-init").read_bytes()


def fixture(program=init, **extras):
    entries = {k: b"placeholder" for k in root["RADIO"] | root["REGDB"]}
    entries.update({"init": program, "sgl-luks-v18": b"luks-v18\n",
                    "usr/sbin/cryptsetup": b"fixture", "usr/sbin/dmsetup": b"fixture"})
    entries.update(extras)
    out, records = io.BytesIO(), {}
    for name, body in entries.items():
        media["arc"]["append"](out, records, name, 0o100755, body)
    media["arc"]["append"](out, records, "TRAILER!!!", 0, b"")
    return gzip.compress(out.getvalue())


class LuksMediaTests(unittest.TestCase):
    def test_disk_does_not_include_installer(self):
        check = media["boot_archive"]
        check(fixture(), True)
        check(fixture(media["compose"]()), False)
        for key in ("payload", "payload/system.ext4", "install-mode", "fs-block-size",
                    "sgl-full-v17", "live-root", "boot-disk"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                check(fixture(**{key: b"no"}), True)

    def test_wrong_boot_program_or_missing_tools(self):
        for data in (fixture(media["compose"]()), fixture(b"true"),
                     fixture(**{"sgl-luks-v18": b"other"}),
                     fixture(**{"usr/sbin/cryptsetup": b""}), fixture(**{"usr/sbin/dmsetup": b""})):
            with self.assertRaises(ValueError):
                media["boot_archive"](data, True)

    def test_verified_mapper_only(self):
        text = media["compose"]().decode()
        self.assertNotIn(media["ROOT_GUID"], text)
        self.assertIn(media["LUKS_GUID"], text)
        self.assertIn('target="/dev/$dm"', text)
        self.assertIn('dd if=/payload/system.ext4 of="$target"', text)
        self.assertNotIn('target=/dev/$rootpart', text)
        self.assertNotIn("install_system()", text)
        self.assertIn('grep -q \'^CRYPT-LUKS2-\'', text)
        self.assertIn('cryptsetup isLuks --type luks2', text)
        self.assertIn('--batch-mode --verify-passphrase', text)
        self.assertNotIn('--key-file', text)

    def test_before_write_guards(self):
        text = media["compose"]().decode()
        auth = text.split("authorize() {")[1].split("\n}")[0]
        self.assertLess(auth.index("--setro"), auth.index("yoga) consent"))
        self.assertLess(auth.index("yoga) consent"), auth.index("--setrw"))
        self.assertIn("t|T) ram_trial; return 1", text)
        self.assertIn('"$reply" = \'BACKUPS READY\'', text)
        self.assertIn('"$reply" = "ERASE $drive $token"', text)
        trial = text.split("ram_trial() {")[1].split("\n}")[0]
        self.assertEqual(trial.count('blockdev --getro "$disk"'), 2)
        self.assertIn("format_and_open /luks-trial/volume", trial)
        self.assertTrue(trial.rstrip().endswith("stop"))
        for forbidden in ("--setrw", "sfdisk", "install_encrypted", "mkfs", "of=\"$disk\""):
            self.assertNotIn(forbidden, trial)

    @unittest.skipUnless(os.name == "posix", "Requires a POSIX shell")
    def test_generated_shell_syntax(self):
        for script in (init, media["compose"]()):
            subprocess.run(["sh", "-n"], input=script, check=True)


if __name__ == "__main__":
    unittest.main()
