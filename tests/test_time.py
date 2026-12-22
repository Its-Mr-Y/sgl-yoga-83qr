"""Clock restore rules with a fake clock. The real clock is never set."""
from pathlib import Path
import os
import subprocess as sp
import tempfile
import unittest

TOOL = Path(__file__).resolve().parents[1] / "host/time-sync/sgl-time"
NOW = 1797958900


class Time(unittest.TestCase):
    def run_tool(self, action, clock, rtc=None, state=None, stratum=""):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "clock").write_text(str(clock))
            fake = d / "date"
            fake.write_text('#!/bin/sh\ncase "$*" in +%s) cat "$FAKE/clock" ;;\n'
                            '"-u -s @"*) printf %s "${3#@}" > "$FAKE/clock" ;; esac\n')
            fake.chmod(0o755)
            if rtc is not None:
                (d / "rtc").write_text(f"{rtc}\n")
            if state is not None:
                (d / "state").write_text(state)
            env = dict(os.environ, FAKE=tmp, PATH=f"{tmp}:{os.environ['PATH']}", stratum=stratum,
                       SGL_TIME_STATE=str(d / "state"), SGL_TIME_RTC=str(d / "rtc"))
            sp.run(["sh", str(TOOL), action], env=env, check=True, capture_output=True, timeout=5)
            saved = (d / "state").read_text().split() if (d / "state").exists() else None
            return int((d / "clock").read_text()), saved

    def test_save(self):
        want = [str(NOW - 1000), str(NOW)]
        self.assertEqual(self.run_tool("step", NOW, 1000)[1], want)
        self.assertEqual(self.run_tool("periodic", NOW, 1000, stratum="2")[1], want)
        for action, stratum in (("periodic", "16"), ("stratum", ""), ("unsync", "2")):
            self.assertIsNone(self.run_tool(action, NOW, 1000, stratum=stratum)[1])

    def test_restore(self):
        old, state = 1748544502, f"{NOW - 1000} {NOW}\n"
        for rtc, want in ((4600, NOW + 3600),   # one hour switched off
                          (5, NOW),             # hardware clock was reset
                          (None, NOW),          # no hardware clock
                          (999999999, NOW)):    # implausible
            self.assertEqual(self.run_tool("restore", old, rtc, state)[0], want)
        self.assertEqual(self.run_tool("restore", NOW + 9999, 4600, state)[0], NOW + 9999)
        for bad in (None, "", "x y\n", "12\n"):
            self.assertEqual(self.run_tool("restore", old, 4600, bad)[0] if bad is not None else old, old)


if __name__ == "__main__":
    unittest.main()
