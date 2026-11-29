# Thermal CLI

`zythermal.py` reads the light-source temperature, the fan state and the
brightness over adb. It is **read-only**: it runs `getprop`, `settings get` and
`logcat -d`, and writes nothing to the projector.

```sh
python3 tools/thermal/zythermal.py status          # one reading
python3 tools/thermal/zythermal.py status --json
python3 tools/thermal/zythermal.py watch -i 5      # repeat until Ctrl-C
python3 tools/thermal/test_zythermal.py            # parser tests, no device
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
model.

## No control yet

The library reads about 30 `vendor.zy.power.*` properties. `tm.temp`,
`tm.reset` and `tm.loglevel` are read inside `Thermistor::getTemperature()`,
`tm.protect` and `tm.policy` inside `ZYPowerManager::RunTraditionalMode()` and
`RunCommon()`, all through `property_get_int32` on each pass of the loop. The
meaning of each numeric value is not decoded yet. The vendor code warns about
"disable fan with Backlight on". Control commands will be added only after
those handlers are disassembled, and each will refuse above the warning
temperature and read its change back.
