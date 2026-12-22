"""Offline tests. All firmware, board data and notices below are synthetic."""
import base64
import contextlib
import hashlib
import io
from pathlib import Path
import runpy
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch


fw = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/wifi-firmware.py"))
board = fw["BOARD"]
scope = fw["fetch"].__globals__


def ie(tag, body):
    return struct.pack("<II", tag, len(body)) + body + b"m" * (-len(body) % 4)


def table(*keys, reg=b"bus=pci"):
    names = b"".join(ie(0, key) for key in keys)
    return (b"QCA-ATH12K-BOARD\0mmm" + ie(0, names + ie(1, b"calibration"))
            + ie(1, ie(0, reg) + ie(1, b"regdb")))


def manifest(files):
    return {name: (len(data), hashlib.sha1(f"blob {len(data)}\0".encode() + data,
                                            usedforsecurity=False).hexdigest())
            for name, data in files.items()}


class Response(io.BytesIO):
    def geturl(self):
        return "https://example.invalid/"


class TestWifiFirmware(unittest.TestCase):
    def test_board_alias_and_variant(self):
        variant = board + b",variant=LE_Altai"
        self.assertEqual(fw["check_boards"](table(b"alias", board, variant)), [variant.decode()])
        self.assertEqual(fw["check_boards"](table(board)), [])

    def test_requires_unqualified_exact_match_and_regdb(self):
        for wrong in (b"bus=pci", board + b",variant=LE_Altai",
                      board.replace(b"e0e9", b"e0ee"), board.replace(b"255", b"254")):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "calibration"):
                fw["check_boards"](table(wrong))
        with self.assertRaisesRegex(ValueError, "regulatory"):
            fw["check_boards"](table(board, reg=b"bus=usb"))

    def test_invalid_board_container(self):
        valid = table(board)
        for malformed in (valid[1:], valid[:-1], valid + b"x", valid + ie(0, ie(0, board)),
                          valid + ie(0, ie(1, b"data")), valid + ie(0, b"")):
            with self.assertRaises(ValueError):
                fw["check_boards"](malformed)

    def test_mirror_uses_same_pinned_license(self):
        name = fw["LICENSE"]
        data = b"test-notice"
        opener = Mock(side_effect=[Response(b"<html>"), Response(base64.b64encode(data))])
        with patch.dict(scope, FILES=manifest({name: data}), urlopen=opener):
            self.assertEqual(fw["download"](name), data)
        self.assertEqual(opener.call_count, 2)
        for call in opener.call_args_list:
            self.assertIn(fw["REVISION"] + "/LICENSES/" + name, call.args[0])

    def test_verified_cache_and_usrmerge_paths(self):
        files = {name: name.encode() for name in fw["FILES"]}
        files["board-2.bin"] = table(board)
        opener = Mock(side_effect=lambda url, timeout: Response(files[url.split("/")[-1]]))
        expected = {"usr/lib/firmware/ath12k/WCN7850/hw2.0/" + name: data
                    for name, data in files.items()}
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), \
                patch.dict(scope, FILES=manifest(files), urlopen=opener):
            self.assertEqual(fw["fetch"](tmp), expected)
            self.assertEqual(fw["fetch"](tmp), expected)
            self.assertEqual(opener.call_count, len(files))
            next(Path(tmp).rglob("m3.bin")).write_bytes(b"xxxxxx")
            with self.assertRaisesRegex(ValueError, "Git blob"):
                fw["fetch"](tmp)

    def test_bad_responses_never_cached(self):
        opener = Mock(side_effect=lambda *a, **kw: Response(b"unexpected contents"))
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), \
                patch.dict(scope, FILES=manifest({"amss.bin": b"expected"}), urlopen=opener):
            with self.assertRaisesRegex(ValueError, "Could not verify"):
                fw["fetch"](tmp)
            self.assertFalse(list(Path(tmp).rglob("amss.bin")))


if __name__ == "__main__":
    unittest.main()
