# Thermal CLI

`zythermal.py` reads the light-source temperature, the fan state and the
brightness over adb. `status` and `watch` are read-only. `brightness`, `poll`,
`policy` and `protect` each write one value, only after a guard reading passes, and then read
it back.

```sh
./nl5h00x thermal                 # menu; also option 9 in ./nl5h00x
./nl5h00x thermal status          # one reading
./nl5h00x thermal status --json
./nl5h00x thermal watch -i 5      # repeat until Ctrl-C
./nl5h00x thermal brightness 150  # 10..255, no root
./nl5h00x thermal poll 200        # thermal loop period, not fan speed
./nl5h00x thermal poll default    # clear, back to 40 ms
./nl5h00x thermal policy 2        # QUIET fan curve, not a fixed RPM
./nl5h00x thermal policy default  # restore the factory curve
./nl5h00x thermal protect 1       # light off at 80 °C, su 0
./nl5h00x thermal protect default # back to 0, log only
uv run python -m unittest discover -s tools/thermal  # tests, no device
```

The launcher uses `uv` offline if installed, otherwise `python3`, and takes `adb`
from `PATH` unless `ADB` is set. You can still run `tools/thermal/zythermal.py` directly.
The thermal target defaults to `192.168.50.229:5555`. Use `thermal --target HOST:PORT status`
or set `NL5H00X_ADB` before opening the menu. Verify the target shown before confirming a change.
The tool refuses any device whose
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
loop set, not RPM. If fan records are missing or incomplete, `status` prints the
other readings and `fan: unavailable`, explains why on stderr, and exits 1.
JSON reports `"fans": null` with a `fan_error` message. This does not mean the
fan is stopped or healthy. `watch` and all setters still require a full reading;
a setter that cannot read it exits 1 before writing anything.

The tool also prints any set value of `vendor.zy.power.tm.temp`,
`tm.policy` or `tm.protect`. Disassembly of `Thermistor::getTemperature()`
shows its last step is `property_get_int32("vendor.zy.power.tm.temp",
measured)`, so a set `tm.temp` replaces the measured temperature for the whole
thermal loop. On the reference unit on 2026-11-29 all three were unset.

Exit codes: 0 ok, 1 missing or malformed value, 2 device unreachable or wrong
model, 3 a guard refused or the read-back did not match.

## Set commands and their guard

Before writing, all four setters take a full reading and refuse (exit 3, nothing
written) when any of these holds: light temperature at or above 75 °C,
`vendor.zy.power.tm.enable` not true, `vendor.zy.power.tm.temp` set, or a fan
reporting `bAbnormal=1`. Values outside the range are refused before any read.

| Command | Writes | Range | Where the range comes from |
| --- | --- | --- | --- |
| `brightness N` | `settings put system screen_brightness N` | 10..255 | `dumpsys power` setting minimum and maximum on this unit |
| `poll MS` | `su 0 setprop vendor.zy.power.ptms MS` | 10..10000 | `ZYPowerManager::updatePollingTimeMs(int)` rejects values outside it; `RunCommon` reads the property with default 40 |
| `policy N` | `su 0 setprop vendor.zy.power.tm.policy N` | 0..3 | ini policy types; 4 NONE has no curve and is refused |
| `protect N` | `su 0 setprop vendor.zy.power.tm.protect N` | 1, 2 | 0 is the default, reached with `protect default` |

`poll`, `policy` and `protect` also accept `default`, which clears the
property so the library falls back to its own default (40 ms, STANDARD, log
only). A runtime property does not survive a reboot unless something sets it
again; these are not `persist.` properties.

`poll` changes how often the thermal loop runs. A longer period means the fan
reacts later to a temperature change, so keep it near the default.

Live checks on 2026-11-29: both range refusals exit 3 without writing, and
`brightness 102` (the current value) wrote and read back 102. `policy 4`, `protect 0` and
`protect x` were refused with exit 3 and the properties stayed unset. `poll`,
`policy` and `protect` have not written to the device; only the tests cover
the write path.

## Decoded vendor.zy.power properties

From disassembly of `/vendor/lib/libhitvservice.so` (SHA-256 `6c52283e...`)
and `/vendor/etc/ZYCustom.ini` on 2026-11-29. Static reading only: none of
these values was set on the device. All three are unset on the reference unit.

**`tm.protect`**: what happens at the emergency temperature (80 °C,
`EMERGENCY_VALUE = 80000`). Unset means `DEFAULT_PROTECT = 0`; the ini comments
it as `0:off 1:on 2:imediately poweroff`. `RunTraditionalMode` reads it on
each pass:

| Value | Rising past 80 °C | Later falling below 70 °C (80 - 10) |
| --- | --- | --- |
| 0 (default) | Logs "Rising Emergency Temperature" only; light stays on | Logs, turns the light back on |
| 1 | `setProjectionBacklight(false)`, light off | Logs "shutdown by reason thermal protection"; stops the fan if it runs, else `sys.powerctl=shutdown,thermal` |
| 2 | Light off, then `sys.powerctl=shutdown,thermal` | As 1 |

So on this unit nothing in this library turns the light off at 80 °C.
The WTProvision overheat dialog and its delayed shutdown are a separate,
Java-side path.

**`tm.policy`**: fan curve. `RunCommon` reads it with default 0 and calls
`updateThermalPolicy`, which logs "No Define Value" or "Illegal Value" for
anything not in the ini table:

| Value | Name | Thresholds (°C) | Fan speeds |
| --- | --- | --- | --- |
| 0 (default) | STANDARD | 40, 50, 60 | 500, 750, 1000 |
| 1 | COOLING | 30, 55, 60 | 500, 750, 1000 |
| 2 | QUIET | -5, 20, 45, 70, 75 | 100, 250, 500, 750, 1000 |
| 3 | FAST | 10, 35, 60, 65 | 250, 500, 750, 1000 |
| 4 | NONE | none | none |

`NONE` has no curve, so it has to be treated as "fan not driven by
temperature". QUIET reaches full speed only at 75 °C, the warning level.

**`llc.mode`**: LED light cycler pattern, read with default 0 and passed to
`updateLedLightMode`, which sets on/off periods through `LedLight::setAttr`.
The ini disables the module (`LED_LIGHT_CYCLER = N`), so the value has no
effect here. The mode numbers are not mapped to names.

## Not controlled

The library reads about 30 `vendor.zy.power.*` properties. `tm.temp`,
`tm.reset` and `tm.loglevel` are read inside `Thermistor::getTemperature()`,
`tm.protect` and `tm.policy` inside `ZYPowerManager::RunTraditionalMode()` and
`RunCommon()`, all through `property_get_int32` on each pass of the loop. The
meaning of each numeric value is not decoded yet. The vendor code warns about
"disable fan with Backlight on". There is deliberately no setter for
`tm.temp` or `tm.enable`, which would blind or disable fan control, nor for
`llc.mode`, whose module is disabled in the ini.
