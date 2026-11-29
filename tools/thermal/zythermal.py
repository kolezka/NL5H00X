#!/usr/bin/env python3
"""Read the projector's light-source temperature, fan and brightness over adb.

status and watch are read-only. A status reading without fan data exits 1
and prints the remaining measurements. Set commands require a full reading
before writing one value and reading it back.

  zythermal.py status            one reading, human readable
  zythermal.py status --json     the same reading as JSON
  zythermal.py watch [-i SEC]    repeat the reading until Ctrl-C
  zythermal.py brightness N      settings screen_brightness, 10..255, no root
  zythermal.py poll MS|default   vendor.zy.power.ptms, 10..10000 ms, needs su 0
  zythermal.py policy N|default  vendor.zy.power.tm.policy, fan curve 0..3, su 0
  zythermal.py protect N|default vendor.zy.power.tm.protect, 1 or 2, su 0

The fan and thermal loop runs in vendor.hisilicon.hardware.hwtvmw@1.0-service
(ZYPowerManager in /vendor/lib/libhitvservice.so). Its log lines are the only
fan telemetry: there is no hwmon, pwm or thermal_zone node on this unit.

Exit codes: 0 ok, 1 a value was missing or malformed, 2 device not reachable
or not the expected model, 3 a guard refused the write or the read-back did
not match.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

DEFAULT_TARGET = "192.168.50.229:5555"
EXPECTED_MODEL = "NL5H00X_TP"
# /vendor/etc/ZYCustom.ini on the reference unit: WARNING 75000, EMERGENCY 80000.
WARNING_C = 75.0
EMERGENCY_C = 80.0

TEMP_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*(?:℃|°C|C)?\s*$")
DUTY_RE = re.compile(r"CoolingFan_(\d+) PWM Duty Change (\d+) => (\d+)!")
FLAGS_RE = re.compile(r"CoolingFan_(\d+) bMaxSpeed=(\d) bAbnormal=(\d)!")


class ReadError(Exception):
    """A value was missing or could not be parsed."""


class DeviceError(Exception):
    """adb could not reach the expected device."""


class GuardError(Exception):
    """A set command refused to write, or its read-back did not match."""


# Range accepted by settings on this unit (mScreenBrightnessSettingMinimum/Maximum).
BRIGHTNESS_MIN, BRIGHTNESS_MAX = 10, 255
# ZYPowerManager::updatePollingTimeMs(int) rejects values below 10 and above
# 10000; RunCommon reads vendor.zy.power.ptms with default 40.
POLL_MIN, POLL_MAX, POLL_DEFAULT = 10, 10000, 40
# ZYCustom.ini [ThermalPolicy] types. 4 (NONE) has no curve, so it is refused.
POLICIES = {0: "STANDARD", 1: "COOLING", 2: "QUIET", 3: "FAST"}
# tm.protect at the 80 °C emergency level: 1 light off, 2 light off and
# shutdown. 0 (log only) is the default and is reached with "default".
PROTECT = {1: "light off at 80 °C", 2: "light off and shutdown at 80 °C"}


def parse_temp(raw):
    """zysys.light_temp, for example '55.1℃ ', to a float in °C."""
    if raw is None or raw.strip() == "":
        raise ReadError("zysys.light_temp is empty")
    m = TEMP_RE.match(raw)
    if not m:
        raise ReadError("zysys.light_temp is malformed: %r" % raw)
    return float(m.group(1))


def parse_bool_prop(name, raw):
    v = (raw or "").strip()
    if v == "":
        raise ReadError("%s is empty" % name)
    if v not in ("true", "false", "1", "0"):
        raise ReadError("%s is malformed: %r" % (name, raw))
    return v in ("true", "1")


def parse_int(name, raw):
    v = (raw or "").strip()
    if v == "" or v == "null":
        raise ReadError("%s is empty" % name)
    try:
        return int(v)
    except ValueError:
        raise ReadError("%s is malformed: %r" % (name, raw))


def parse_fan_log(text):
    """Latest duty and flags per fan from ZYPowerManager log lines.

    The duty in 'Duty Change A => B' is the value the loop set (B). Returns
    {fan_index: {"duty": int, "max_speed": bool, "abnormal": bool}}.
    """
    fans = {}
    for line in text.splitlines():
        m = DUTY_RE.search(line)
        if m:
            fans.setdefault(int(m.group(1)), {})["duty"] = int(m.group(3))
            continue
        m = FLAGS_RE.search(line)
        if m:
            f = fans.setdefault(int(m.group(1)), {})
            f["max_speed"] = m.group(2) == "1"
            f["abnormal"] = m.group(3) == "1"
    if not fans:
        raise ReadError("no ZYPowerManager fan lines in the log buffer")
    for idx, f in fans.items():
        missing = {"duty", "max_speed", "abnormal"} - set(f)
        if missing:
            raise ReadError("fan %d: no %s in the log buffer" % (idx, ", ".join(sorted(missing))))
    return fans


OVERRIDE_PROPS = ("vendor.zy.power.tm.temp", "vendor.zy.power.tm.policy",
                  "vendor.zy.power.tm.protect")


def parse_overrides(text):
    """Set values of the properties the thermal loop reads at runtime.

    Thermistor::getTemperature() returns property_get_int32(tm.temp, measured),
    so a set tm.temp replaces the measured temperature.
    """
    # One getprop line per property; an unset property prints an empty line.
    vals = text.replace("\r", "").split("\n")
    if vals and vals[0] == "":
        vals = vals[1:]  # newline after the section separator
    if vals and vals[-1] == "":
        vals = vals[:-1]  # newline that ends the last getprop
    if len(vals) != len(OVERRIDE_PROPS):
        raise ReadError("override section has %d lines, expected %d"
                        % (len(vals), len(OVERRIDE_PROPS)))
    return {k: v.strip() for k, v in zip(OVERRIDE_PROPS, vals) if v.strip()}


def classify(temp_c):
    if temp_c >= EMERGENCY_C:
        return "EMERGENCY"
    if temp_c >= WARNING_C:
        return "WARNING"
    return "ok"


class Adb:
    def __init__(self, target, adb_path=None):
        self.target = target
        self.adb = adb_path or os.environ.get("ADB") or "/opt/homebrew/bin/adb"
        self.env = dict(os.environ, ADB_USB="0")

    def _run(self, args, timeout=20):
        try:
            p = subprocess.run([self.adb] + args, env=self.env, capture_output=True,
                               text=True, timeout=timeout)
        except FileNotFoundError:
            raise DeviceError("adb not found at %s" % self.adb)
        except subprocess.TimeoutExpired:
            raise DeviceError("adb %s timed out" % " ".join(args[:1]))
        return p

    def connect(self):
        # adb connect exits 0 even on failure, so judge by the text.
        p = self._run(["connect", self.target])
        out = (p.stdout + p.stderr).strip()
        if "connected to" not in out:
            raise DeviceError("adb connect %s: %s" % (self.target, out or "no output"))

    def shell(self, cmd):
        p = self._run(["-s", self.target, "shell", cmd])
        if p.returncode != 0:
            raise DeviceError("adb shell failed (exit %d): %s" % (p.returncode, p.stderr.strip()))
        return p.stdout


def read_status(adb, *, allow_missing_fans=False):
    adb.connect()
    sep = "__ZYTHERMAL_SEP__"
    out = adb.shell("; echo %s; ".join([
        "getprop ro.product.model",
        "getprop zysys.light_temp",
        "getprop vendor.zy.power.tm.enable",
        "settings get system screen_brightness",
        "logcat -d -s ZYPowerManager:V | tail -n 200",
        "getprop vendor.zy.power.tm.temp; getprop vendor.zy.power.tm.policy; "
        "getprop vendor.zy.power.tm.protect",
    ]) % ((sep,) * 5))
    parts = out.split(sep)
    if len(parts) != 6:
        raise ReadError("unexpected shell output: %d sections" % len(parts))
    model = parts[0].strip()
    if model != EXPECTED_MODEL:
        raise DeviceError("model is %r, expected %s" % (model, EXPECTED_MODEL))
    temp = parse_temp(parts[1].strip("\r\n"))
    status = {
        "model": model,
        "light_temp_c": temp,
        "level": classify(temp),
        "thermal_management": parse_bool_prop("vendor.zy.power.tm.enable", parts[2]),
        "brightness": parse_int("screen_brightness", parts[3]),
        "overrides": parse_overrides(parts[5]),
    }
    try:
        status["fans"] = parse_fan_log(parts[4])
    except ReadError as e:
        if not allow_missing_fans:
            raise
        status.update(fans=None, fan_error=str(e))
    return status


def guard(s):
    """Refuse a write unless the thermal loop looks healthy."""
    if s["light_temp_c"] >= WARNING_C:
        raise GuardError("light temperature %.1f °C is at or above %.0f °C"
                         % (s["light_temp_c"], WARNING_C))
    if not s["thermal_management"]:
        raise GuardError("vendor.zy.power.tm.enable is not true")
    if "vendor.zy.power.tm.temp" in s["overrides"]:
        raise GuardError("vendor.zy.power.tm.temp is set, the measured temperature is not used")
    for idx, f in s["fans"].items():
        if f["abnormal"]:
            raise GuardError("fan %d reports bAbnormal=1" % idx)


def guarded_status(adb):
    try:
        s = read_status(adb)
    except ReadError as e:
        raise ReadError("%s; nothing written" % e) from e
    guard(s)
    return s


def set_brightness(adb, value):
    if not BRIGHTNESS_MIN <= value <= BRIGHTNESS_MAX:
        raise GuardError("brightness %d outside %d..%d" % (value, BRIGHTNESS_MIN, BRIGHTNESS_MAX))
    s = guarded_status(adb)
    before = s["brightness"]
    adb.shell("settings put system screen_brightness %d" % value)
    after = parse_int("screen_brightness", adb.shell("settings get system screen_brightness"))
    if after != value:
        raise GuardError("read-back screen_brightness=%d, expected %d" % (after, value))
    return before, after


def _set_vendor_prop(adb, name, value):
    """Guarded root setprop with read-back. value None clears the property."""
    guarded_status(adb)
    before = adb.shell("getprop %s" % name).strip()
    text = "" if value is None else str(value)
    out = adb.shell("su 0 setprop %s '%s'; echo __RC__=$?" % (name, text))
    if "__RC__=0" not in out:
        raise GuardError("setprop failed: %s" % out.strip())
    after = adb.shell("getprop %s" % name).strip()
    if after != text:
        raise GuardError("read-back %s=%r, expected %r" % (name, after, text))
    return before, after


def set_poll(adb, value):
    """value None restores the default by clearing the property."""
    if value is not None and not POLL_MIN <= value <= POLL_MAX:
        raise GuardError("poll %d ms outside %d..%d" % (value, POLL_MIN, POLL_MAX))
    return _set_vendor_prop(adb, "vendor.zy.power.ptms", value)


def set_policy(adb, value):
    if value is not None and value not in POLICIES:
        raise GuardError("policy %d not one of %s (4 NONE has no fan curve)"
                         % (value, sorted(POLICIES)))
    return _set_vendor_prop(adb, "vendor.zy.power.tm.policy", value)


def set_protect(adb, value):
    if value is not None and value not in PROTECT:
        raise GuardError("protect %d not one of %s; use 'default' for 0" % (value, sorted(PROTECT)))
    return _set_vendor_prop(adb, "vendor.zy.power.tm.protect", value)


def parse_value_arg(text):
    if text == "default":
        return None
    try:
        return int(text)
    except ValueError:
        raise GuardError("value %r is not a number or 'default'" % text)


def format_status(s):
    lines = [
        "model              %s" % s["model"],
        "light temperature  %.1f °C (%s; warning %.0f, emergency %.0f)"
        % (s["light_temp_c"], s["level"], WARNING_C, EMERGENCY_C),
        "thermal management %s" % ("on" if s["thermal_management"] else "OFF"),
        "brightness         %d/255" % s["brightness"],
    ]
    for k, v in sorted(s["overrides"].items()):
        lines.append("OVERRIDE           %s=%s" % (k, v))
    if "vendor.zy.power.tm.temp" in s["overrides"]:
        lines.append("WARNING            tm.temp replaces the measured temperature")
    if s["fans"] is None:
        lines.append("fan: unavailable")
        return "\n".join(lines)
    for idx in sorted(s["fans"]):
        f = s["fans"][idx]
        lines.append("fan %d              duty %d, max_speed %s, abnormal %s"
                     % (idx, f["duty"], int(f["max_speed"]), int(f["abnormal"])))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--target", default=os.environ.get("NL5H00X_ADB", DEFAULT_TARGET))
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("status")
    st.add_argument("--json", action="store_true")
    wa = sub.add_parser("watch")
    wa.add_argument("-i", "--interval", type=float, default=5.0)
    br = sub.add_parser("brightness")
    br.add_argument("value", type=int)
    po = sub.add_parser("poll")
    po.add_argument("value", help="milliseconds, or 'default' for %d" % POLL_DEFAULT)
    pl = sub.add_parser("policy")
    pl.add_argument("value", help="0 STANDARD, 1 COOLING, 2 QUIET, 3 FAST, or 'default'")
    pr = sub.add_parser("protect")
    pr.add_argument("value", help="1 light off, 2 light off and shutdown, or 'default'")
    args = ap.parse_args(argv)

    adb = Adb(args.target)
    try:
        if args.cmd == "status":
            s = read_status(adb, allow_missing_fans=True)
            print(json.dumps(s, ensure_ascii=False) if args.json else format_status(s))
            if s["fans"] is None:
                print("partial reading: %s" % s["fan_error"], file=sys.stderr)
                return 1
            return 0
        if args.cmd == "brightness":
            before, after = set_brightness(adb, args.value)
            print("screen_brightness %d -> %d" % (before, after))
            return 0
        if args.cmd in ("poll", "policy", "protect"):
            value = parse_value_arg(args.value)
            setter, name, unset = {
                "poll": (set_poll, "vendor.zy.power.ptms", "%d ms" % POLL_DEFAULT),
                "policy": (set_policy, "vendor.zy.power.tm.policy", "0 STANDARD"),
                "protect": (set_protect, "vendor.zy.power.tm.protect", "0 log only"),
            }[args.cmd]
            before, after = setter(adb, value)
            print("%s %r -> %r (unset = %s)" % (name, before, after, unset))
            return 0
        while True:
            s = read_status(adb)
            f = ", ".join("fan%d %d%s" % (i, v["duty"], " ABNORMAL" if v["abnormal"] else "")
                          for i, v in sorted(s["fans"].items()))
            print("%s  %.1f °C %s  %s  bl %d" % (time.strftime("%H:%M:%S"), s["light_temp_c"],
                                                s["level"], f, s["brightness"]), flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0
    except DeviceError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2
    except ReadError as e:
        print("error: %s" % e, file=sys.stderr)
        return 1
    except GuardError as e:
        print("refused: %s" % e, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
