#!/usr/bin/env python3
"""Parser and boundary tests for zythermal.py. No device needed."""
import io
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zythermal as z  # noqa: E402

LOG = """\
11-29 04:16:30.820  1578  1846 D ZYPowerManager: [Run:860] CoolingFan_0 bMaxSpeed=0 bAbnormal=0!
11-29 04:16:32.826  1578  1846 D ZYPowerManager: [Run:859] CoolingFan_0 PWM Duty Change 636 => 609!
11-29 04:16:32.826  1578  1846 D ZYPowerManager: [Run:860] CoolingFan_0 bMaxSpeed=0 bAbnormal=1!
"""
SEP = "__ZYTHERMAL_SEP__"


def shell_output(model="NL5H00X_TP", temp="55.1℃ ", tm="true", bl="102", log=LOG,
                 ov="\n\n\n"):
    return ("\n%s\n" % SEP).join([model, temp, tm, bl, log, ov])


class FakeAdb:
    def __init__(self, out):
        self.out = out

    def connect(self):
        pass

    def shell(self, cmd):
        return self.out


class Parsers(unittest.TestCase):
    def test_temp_valid(self):
        self.assertEqual(z.parse_temp("55.1℃ "), 55.1)
        self.assertEqual(z.parse_temp("56"), 56.0)

    def test_temp_missing_and_malformed_are_errors(self):
        with self.assertRaisesRegex(z.ReadError, "empty"):
            z.parse_temp("")
        with self.assertRaisesRegex(z.ReadError, "malformed"):
            z.parse_temp("hot")

    def test_fan_log_takes_latest(self):
        fans = z.parse_fan_log(LOG)
        self.assertEqual(fans, {0: {"duty": 609, "max_speed": False, "abnormal": True}})

    def test_fan_log_empty_is_error_not_idle(self):
        with self.assertRaisesRegex(z.ReadError, "no ZYPowerManager"):
            z.parse_fan_log("--------- beginning of main\n")

    def test_fan_log_partial_is_error(self):
        with self.assertRaisesRegex(z.ReadError, "no duty"):
            z.parse_fan_log(LOG.splitlines()[0])

    def test_classify(self):
        self.assertEqual(z.classify(55.0), "ok")
        self.assertEqual(z.classify(75.0), "WARNING")
        self.assertEqual(z.classify(80.0), "EMERGENCY")


class ReadStatus(unittest.TestCase):
    def test_valid(self):
        s = z.read_status(FakeAdb(shell_output()))
        self.assertEqual(s["light_temp_c"], 55.1)
        self.assertTrue(s["thermal_management"])
        self.assertEqual(s["brightness"], 102)
        self.assertEqual(s["fans"][0]["duty"], 609)

    def test_wrong_model_refused(self):
        with self.assertRaises(z.DeviceError):
            z.read_status(FakeAdb(shell_output(model="OtherBox")))

    def test_malformed_tm_enable_is_error(self):
        with self.assertRaisesRegex(z.ReadError, "tm.enable is malformed"):
            z.read_status(FakeAdb(shell_output(tm="maybe")))

    def test_missing_brightness_is_error(self):
        with self.assertRaisesRegex(z.ReadError, "screen_brightness is empty"):
            z.read_status(FakeAdb(shell_output(bl="null")))


class Overrides(unittest.TestCase):
    def test_none_set(self):
        self.assertEqual(z.read_status(FakeAdb(shell_output()))["overrides"], {})

    def test_temp_override_reported(self):
        s = z.read_status(FakeAdb(shell_output(ov="40\n\n\n")))
        self.assertEqual(s["overrides"], {"vendor.zy.power.tm.temp": "40"})
        self.assertIn("replaces the measured temperature", z.format_status(s))

    def test_truncated_section_is_error(self):
        with self.assertRaisesRegex(z.ReadError, "override section"):
            z.read_status(FakeAdb(shell_output(ov="40\n")))


class MainExitCodes(unittest.TestCase):
    def run_main(self, out):
        orig = z.Adb
        z.Adb = lambda target: FakeAdb(out)
        try:
            o, e = io.StringIO(), io.StringIO()
            with redirect_stdout(o), redirect_stderr(e):
                rc = z.main(["status"])
            return rc, o.getvalue(), e.getvalue()
        finally:
            z.Adb = orig

    def test_ok(self):
        rc, out, _ = self.run_main(shell_output())
        self.assertEqual(rc, 0)
        self.assertIn("55.1 °C (ok", out)

    def test_empty_log_exits_1_with_message(self):
        rc, out, err = self.run_main(shell_output(log=""))
        self.assertEqual(rc, 1)
        self.assertEqual(out, "")
        self.assertIn("no ZYPowerManager fan lines", err)

    def test_wrong_model_exits_2(self):
        rc, _, err = self.run_main(shell_output(model="X"))
        self.assertEqual(rc, 2)
        self.assertIn("expected NL5H00X_TP", err)


if __name__ == "__main__":
    unittest.main()
