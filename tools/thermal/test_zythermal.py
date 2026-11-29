#!/usr/bin/env python3
"""Parser and boundary tests for zythermal.py. No device needed."""
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zythermal as z  # noqa: E402

LOG = """\
11-29 04:16:30.820  1578  1846 D ZYPowerManager: [Run:860] CoolingFan_0 bMaxSpeed=0 bAbnormal=0!
11-29 04:16:32.826  1578  1846 D ZYPowerManager: [Run:859] CoolingFan_0 PWM Duty Change 636 => 609!
11-29 04:16:32.826  1578  1846 D ZYPowerManager: [Run:860] CoolingFan_0 bMaxSpeed=0 bAbnormal=0!
"""
ABNORMAL_LOG = LOG.rstrip("\n").rsplit("\n", 1)[0] + "\n" + \
    "11-29 04:16:32.826  1578  1846 D ZYPowerManager: [Run:860] CoolingFan_0 bMaxSpeed=0 bAbnormal=1!\n"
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
        self.assertEqual(z.parse_fan_log(LOG),
                         {0: {"duty": 609, "max_speed": False, "abnormal": False}})
        self.assertEqual(z.parse_fan_log(ABNORMAL_LOG)[0]["abnormal"], True)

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


class RecordingAdb:
    """Status reads return a fixed output; writes are recorded and stored."""

    def __init__(self, status, ptms="", su_ok=True, sticky_brightness=None, sticky_ptms=None):
        self.status = status
        self.ptms = ptms
        self.brightness = "102"
        self.su_ok = su_ok
        self.sticky = sticky_brightness
        self.writes = []
        self.sticky_ptms = sticky_ptms
        self.props = {"vendor.zy.power.ptms": ptms}

    def connect(self):
        pass

    def shell(self, cmd):
        if cmd.startswith("getprop ro.product.model"):
            return self.status
        if cmd.startswith("settings put system screen_brightness "):
            self.writes.append(cmd)
            self.brightness = self.sticky or cmd.rsplit(" ", 1)[1]
            return ""
        if cmd == "settings get system screen_brightness":
            return self.brightness + "\n"
        if cmd.startswith("su 0 setprop vendor.zy.power."):
            self.writes.append(cmd)
            if not self.su_ok:
                return "su: permission denied\n__RC__=1\n"
            name = cmd.split()[3]
            value = cmd.split("'")[1]
            if name == "vendor.zy.power.ptms" and self.sticky_ptms is not None:
                value = self.sticky_ptms
            self.props[name] = value
            return "__RC__=0\n"
        if cmd.startswith("getprop vendor.zy.power."):
            return self.props.get(cmd.split()[1], "") + "\n"
        raise AssertionError("unexpected command: %s" % cmd)


class Setters(unittest.TestCase):
    def test_brightness_writes_and_reads_back(self):
        adb = RecordingAdb(shell_output())
        self.assertEqual(z.set_brightness(adb, 150), (102, 150))
        self.assertEqual(adb.writes, ["settings put system screen_brightness 150"])

    def test_brightness_out_of_range_writes_nothing(self):
        adb = RecordingAdb(shell_output())
        with self.assertRaisesRegex(z.GuardError, "outside 10..255"):
            z.set_brightness(adb, 5)
        self.assertEqual(adb.writes, [])

    def test_brightness_readback_mismatch_refused(self):
        adb = RecordingAdb(shell_output(), sticky_brightness="102")
        with self.assertRaisesRegex(z.GuardError, "read-back screen_brightness=102"):
            z.set_brightness(adb, 150)

    def test_poll_writes_and_reads_back(self):
        adb = RecordingAdb(shell_output())
        self.assertEqual(z.set_poll(adb, 200), ("", "200"))
        self.assertEqual(adb.writes, ["su 0 setprop vendor.zy.power.ptms '200'; echo __RC__=$?"])

    def test_poll_default_clears(self):
        adb = RecordingAdb(shell_output(), ptms="200")
        self.assertEqual(z.set_poll(adb, None), ("200", ""))

    def test_poll_out_of_range_writes_nothing(self):
        adb = RecordingAdb(shell_output())
        for v in (9, 10001):
            with self.assertRaisesRegex(z.GuardError, "outside 10..10000"):
                z.set_poll(adb, v)
        self.assertEqual(adb.writes, [])

    def test_poll_readback_mismatch_refused(self):
        adb = RecordingAdb(shell_output(), sticky_ptms="")
        with self.assertRaisesRegex(z.GuardError, "read-back vendor.zy.power.ptms=''"):
            z.set_poll(adb, 200)

    def test_poll_su_failure_refused(self):
        adb = RecordingAdb(shell_output(), su_ok=False)
        with self.assertRaisesRegex(z.GuardError, "setprop failed"):
            z.set_poll(adb, 200)


class PolicyProtect(unittest.TestCase):
    def test_policy_writes_and_reads_back(self):
        adb = RecordingAdb(shell_output())
        self.assertEqual(z.set_policy(adb, 1), ("", "1"))
        self.assertEqual(adb.writes, ["su 0 setprop vendor.zy.power.tm.policy '1'; echo __RC__=$?"])

    def test_policy_none_and_unknown_refused(self):
        adb = RecordingAdb(shell_output())
        for v in (4, -1, 5):
            with self.assertRaisesRegex(z.GuardError, "not one of"):
                z.set_policy(adb, v)
        self.assertEqual(adb.writes, [])

    def test_policy_default_clears(self):
        adb = RecordingAdb(shell_output())
        adb.props["vendor.zy.power.tm.policy"] = "2"
        self.assertEqual(z.set_policy(adb, None), ("2", ""))

    def test_protect_accepts_1_and_2(self):
        for v in (1, 2):
            adb = RecordingAdb(shell_output())
            self.assertEqual(z.set_protect(adb, v), ("", str(v)))

    def test_protect_zero_and_unknown_refused(self):
        adb = RecordingAdb(shell_output())
        for v in (0, 3, -1):
            with self.assertRaisesRegex(z.GuardError, "not one of"):
                z.set_protect(adb, v)
        self.assertEqual(adb.writes, [])

    def test_protect_guarded(self):
        adb = RecordingAdb(shell_output(temp="76℃"))
        with self.assertRaisesRegex(z.GuardError, "at or above 75"):
            z.set_protect(adb, 1)
        self.assertEqual(adb.writes, [])

    def test_main_policy_default(self):
        orig = z.Adb
        fake = RecordingAdb(shell_output())
        fake.props["vendor.zy.power.tm.policy"] = "3"
        z.Adb = lambda target: fake
        try:
            o = io.StringIO()
            with redirect_stdout(o), redirect_stderr(io.StringIO()):
                rc = z.main(["policy", "default"])
        finally:
            z.Adb = orig
        self.assertEqual(rc, 0)
        self.assertEqual(fake.props["vendor.zy.power.tm.policy"], "")
        self.assertIn("'3' -> ''", o.getvalue())


class Guards(unittest.TestCase):
    def refused(self, status, pattern):
        adb = RecordingAdb(status)
        with self.assertRaisesRegex(z.GuardError, pattern):
            z.set_brightness(adb, 150)
        with self.assertRaisesRegex(z.GuardError, pattern):
            z.set_poll(adb, 200)
        self.assertEqual(adb.writes, [])

    def test_hot_refused(self):
        self.refused(shell_output(temp="75.0℃"), "at or above 75")

    def test_just_below_warning_allowed(self):
        adb = RecordingAdb(shell_output(temp="74.9℃"))
        z.set_brightness(adb, 150)
        self.assertEqual(len(adb.writes), 1)

    def test_thermal_management_off_refused(self):
        self.refused(shell_output(tm="false"), "tm.enable is not true")

    def test_temp_override_refused(self):
        self.refused(shell_output(ov="40\n\n\n"), "tm.temp is set")

    def test_abnormal_fan_refused(self):
        self.refused(shell_output(log=ABNORMAL_LOG), "fan 0 reports bAbnormal=1")


class MainExitCodes(unittest.TestCase):
    def run_main(self, out, *args):
        orig = z.Adb
        z.Adb = lambda target: FakeAdb(out)
        try:
            o, e = io.StringIO(), io.StringIO()
            with redirect_stdout(o), redirect_stderr(e):
                rc = z.main(list(args) or ["status"])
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
        self.assertIn("55.1 °C", out)
        self.assertIn("102/255", out)
        self.assertIn("fan: unavailable", out)
        self.assertIn("no ZYPowerManager fan lines", err)

    def test_partial_json_is_decodable_and_reports_missing_fan(self):
        rc, out, err = self.run_main(shell_output(log=LOG.splitlines()[0]), "status", "--json")
        self.assertEqual(rc, 1)
        self.assertTrue(out, "expected a partial JSON reading on stdout")
        reading = json.loads(out)
        self.assertIsNone(reading["fans"])
        self.assertEqual(reading["light_temp_c"], 55.1)
        self.assertEqual(reading["brightness"], 102)
        self.assertIn("no duty", reading["fan_error"])
        self.assertIn("no duty", err)

    def test_missing_fan_does_not_hide_an_invalid_measurement(self):
        rc, out, err = self.run_main(shell_output(temp="broken", log=""))
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("light_temp is malformed", err)

    def test_setters_refuse_before_any_write_without_complete_fan_data(self):
        from unittest.mock import patch
        for cmd, value in [("brightness", "150"), ("poll", "200"), ("policy", "2"), ("protect", "1")]:
            for log in ("", LOG.splitlines()[0]):
                with self.subTest(cmd=cmd, log=log):
                    adb = RecordingAdb(shell_output(log=log))
                    err = io.StringIO()
                    with patch.object(z, "Adb", return_value=adb), redirect_stderr(err):
                        rc = z.main([cmd, value])
                    self.assertEqual(adb.writes, [])
                    self.assertNotEqual(rc, 0)
                    self.assertIn("nothing written", err.getvalue())

    def test_wrong_model_exits_2(self):
        rc, _, err = self.run_main(shell_output(model="X"))
        self.assertEqual(rc, 2)
        self.assertIn("expected NL5H00X_TP", err)

    def test_guard_refusal_exits_3(self):
        orig = z.Adb
        z.Adb = lambda target: RecordingAdb(shell_output(temp="80℃"))
        try:
            e = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(e):
                rc = z.main(["poll", "200"])
        finally:
            z.Adb = orig
        self.assertEqual(rc, 3)
        self.assertIn("refused: light temperature 80.0", e.getvalue())


if __name__ == "__main__":
    unittest.main()
