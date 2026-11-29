# Thermal CLI

`zythermal.py` reads the light-source temperature, the fan state and the
brightness over adb. `status` and `watch` are read-only. `brightness` and
`poll` each write one value, only after a guard reading passes, and then read
it back.

```sh
python3 tools/thermal/zythermal.py status          # one reading
python3 tools/thermal/zythermal.py status --json
python3 tools/thermal/zythermal.py watch -i 5      # repeat until Ctrl-C
python3 tools/thermal/zythermal.py brightness 150  # 10..255, no root
python3 tools/thermal/zythermal.py poll 200        # thermal loop period, ms, su 0
python3 tools/thermal/zythermal.py poll default    # clear, back to 40 ms
python3 tools/thermal/test_zythermal.py            # tests, no device
```

Target defaults to `192.168.50.229:5555`. Override it with `--target` or
`NL5H00X_ADB`, and the adb binary with `ADB`. The tool refuses any device whose
`ro.product.model` is not `NL5H00X_TP`.

## Where the values come from

| Value | Source |
| --- | --- |
| Light temperature | `zysys.light_temp`, for example `55.1℃` |
| Warning and emergency levels | 75 and 80 °C, copied from `/vendor/etc/ZYCustom.ini` on the reference unit, not read live |
| Thermal management | `vendor.zy.power.tm.enable` |
| Brightness | `settings get system screen_brightness` (0-255) |
| Fan duty and flags | latest `ZYPowerManager` lines `CoolingFan_N PWM Duty Change A => B!` and `bMaxSpeed=X bAbnormal=Y!` |

The fan loop runs in `vendor.hisilicon.hardware.hwtvmw@1.0-service`, inside
`/vendor/lib/libhitvservice.so`. This unit has no hwmon, pwm or thermal_zone
nodes, so the log is the only fan telemetry. Duty is the raw PWM value the
loop set, not RPM. A value that is missing or malformed exits 1 with a message,
never a blank or zero reading.

The tool also prints any set value of `vendor.zy.power.tm.temp`,
`tm.policy` or `tm.protect`. Disassembly of `Thermistor::getTemperature()`
shows its last step is `property_get_int32("vendor.zy.power.tm.temp",
measured)`, so a set `tm.temp` replaces the measured temperature for the whole
thermal loop. On the reference unit on 2026-11-29 all three were unset.

Exit codes: 0 ok, 1 missing or malformed value, 2 device unreachable or wrong
model, 3 a guard refused or the read-back did not match.

## Set commands and their guard

Before writing, both commands take a full reading and refuse (exit 3, nothing
written) when any of these holds: light temperature at or above 75 °C,
`vendor.zy.power.tm.enable` not true, `vendor.zy.power.tm.temp` set, or a fan
reporting `bAbnormal=1`. Values outside the range are refused before any read.

| Command | Writes | Range | Where the range comes from |
| --- | --- | --- | --- |
| `brightness N` | `settings put system screen_brightness N` | 10..255 | `dumpsys power` setting minimum and maximum on this unit |
| `poll MS` | `su 0 setprop vendor.zy.power.ptms MS` | 10..10000 | `ZYPowerManager::updatePollingTimeMs(int)` rejects values outside it; `RunCommon` reads the property with default 40 |

`poll` changes how often the thermal loop runs. A longer period means the fan
reacts later to a temperature change, so keep it near the default.

Live checks on 2026-11-29: both range refusals exit 3 without writing, and
`brightness 102` (the current value) wrote and read back 102. `poll` has not
been run against the device; only the tests cover it.

## Not controlled

The library reads about 30 `vendor.zy.power.*` properties. `tm.temp`,
`tm.reset` and `tm.loglevel` are read inside `Thermistor::getTemperature()`,
`tm.protect` and `tm.policy` inside `ZYPowerManager::RunTraditionalMode()` and
`RunCommon()`, all through `property_get_int32` on each pass of the loop. The
meaning of each numeric value is not decoded yet. The vendor code warns about
"disable fan with Backlight on". There is deliberately no setter for
`tm.temp`, `tm.enable`, `tm.policy`, `tm.protect` or `llc.mode`: the first two
would blind or disable fan control, and the values of the others are not
decoded.
