# Vendor telemetry, OTA and the update question

**Summary:** the boot and network-change code can start a reporting service;
starting the service is not evidence of an upload on every event.
Depending on connectivity and activation state, `com.newlink.service` can post
the Wi-Fi MAC, a city derived from a geo-IP lookup and vendor metadata to
`www.newlinksz.com`, all over plain HTTP. There is no silent OTA path: the only
firmware installer is a user-driven screen in the vendor settings app, and the
vendor's update package returns 404 anyway. Android itself cannot be updated on
this hardware. The safe way to stop the reporting is a DNS or firewall block on
the router, not `pm disable`.

Measured 2026-09-14 on the reference unit (build `eng.hudson.20220706`,
Android 9, security patch 2019-11-05) by reading the live device over adb and
decompiling the vendor APKs on the host. Nothing on the device was changed.

---

## 1. What phones home

### `com.newlink.service`

Privileged system app (`/system/priv-app/NewLinkService`, shared uid
`android.uid.system`), holding `INSTALL_PACKAGES`, `RECOVERY`, `REBOOT`,
`WRITE_SECURE_SETTINGS`, `ACCESS_FINE_LOCATION` and `READ_PHONE_STATE`.

Trigger chain:

1. `BootCompleteReceiver` starts `BootService`.
2. `BootService` waits 60 s, then starts `MyServices`.
3. When Android calls `NetWorkChangeReceiver.onReceive`, the method logs the
   action and requests `MyServices` without testing connectivity. The manifest
   declaration has no recorded action. `BootService` declares a field of type
   `NetWorkChangeReceiver`, but neither its constructor nor `onCreate()`
   constructs or registers that receiver. Its `onDestroy()` only calls the
   superclass. REA found no incoming reference to the receiver constructor in
   this APK. As a control, the same constructor lookup found `BootService$3`
   called by `BootService.onStartCommand` at DEX code-unit offset 43. This
   narrows the direct construction path; it does not rule out instantiation
   by the Android framework or reflection, or establish live event delivery.
   `MyServices` checks connectivity before preparing a report; see the
   [boot reporting trace](ANDROID_REA_2026-11-27.md#data-prepared-by-the-boot-reporting-service-rea).

`MyServices` builds one JSON object (class `com.newlink.service.Entity`) and
sends it to three endpoints with OkHttp:

| Endpoint | Purpose |
|----------|---------|
| `http://www.newlinksz.com/product/update` | Device activation. The response sets `persist.sys.authenticate=1` and `persist.sys.date`. Despite the name, this is not a firmware update. |
| `http://www.newlinksz.com/product/verification` | Sent when activated. |
| `http://www.newlinksz.com/product/usetime` | Sent when activated. |

Fields in the JSON (`com.newlink.service.Entity`, full list from the dex on
2026-10-25): `macaddr`, `city`, `project_id`, `cusname`, `batch`,
`systemVersion`, `usetime`, `authenticate`, `createtime`, `args`, `hint`. `city`
comes from a separate GET to `http://whois.pconline.com.cn/ip.jsp`, a Chinese
geo-IP service on China Telecom's network. `https://www.baidu.com` is used only
as a connectivity probe. The MAC is read with `Runtime.exec("cat
/sys/class/net/wlan0/address")`.

**It does not send GPS coordinates.** `Util.getLngAndLatWithNetwork()` exists in
the dex, checks `ACCESS_FINE_LOCATION`, calls `getLastKnownLocation` and
reverse-geocodes the result, but it has zero call sites anywhere in the APK
(positive control: `getMac` has three). It is dead code. The location permission
the package holds is real; the use of it is not.

**It does not download or run code.** The response bodies go into a
`ByteArrayOutputStream` and are parsed; nothing writes them to disk. There is no
`DexClassLoader`, `ProcessBuilder`, `RecoverySystem`, `installPackage` or
`setExecutable` anywhere in the dex. The four `Runtime.exec` calls are two
`cat` of a MAC address, one `chmod 666` on a file copied from a USB stick, and
one `ping -c 3`. The only persistent writes driven by the network path are
`persist.sys.authenticate=1` and `persist.sys.date`.

Confirmed live, not only in code: at audit time `netstat` on the device showed
the `com.newlink.service` process with a connection to `171.105.61.4:80`, one of
the A records of `whois.pconline.com.cn`.

The activation flag can only be set, never cleared: the sole writer in the code
is `Util.setAuthenticate()`, which hardcodes `"1"`. The reference unit was
activated on 2023-09-20 according to `persist.sys.date`.

### Other vendor endpoints

Every vendor APK was checked, including the HiSilicon ones that ship without
`classes.dex` (their code lives in `oat/arm/*.vdex`, which a dex-only scan
misses).

| Package | Endpoint | When it fires |
|---------|----------|---------------|
| `com.zhiying.settings` | `ro.zhiying.server` + `ro.zhiying.update_url`, fallback `http://121.40.159.114` (Alibaba Cloud) | Only when the user opens the system update screen |
| `com.newlink.hisetting` | `http://www.newlinksz.com/app/OurAppUpdateANDIMG` | Only when the user opens the vendor app-store screen |
| `com.newlink.wtprovision` | `http://101.35.187.203/app/OurAppUpdateANDIMG`, `http://cdn.newlink-sz.com/qiniu/appstore/4/ZYLive.apk` | First-run wizard. Already completed (`zysys.wizard.first=false`); no ZYLive package is installed |
| `com.newlink.cast`, `com.newlink.isuperred.ijkplayer` | Apple HLS sample streams | Never; library test constants |
| All HiSilicon apps, `com.zhiying.powerservice`, `com.zhiying.sourceui`, `com.newlink.filemanager`, `com.newlink.nlsource`, `com.newlink.hisilauncher`, `com.example.bluetoothsetting` | none | n/a |

`system_server` connections to Google addresses are the stock connectivity
check and NTP.

## 2. What `com.newlink.service` is for

It is the factory tool that stayed on the shipped device. Besides the reporting
above it contains:

- **Activation gate.** If `persist.sys.authenticate` is not `1` and the network
  is up, `BootService` shows an overlay window and starts `ActivationActivity`,
  which sends the user to WiFi settings. Idle on an activated unit.
- **USB provisioning.** `UsbReceiver` on `MEDIA_MOUNTED` runs
  `UsbIntentService`, which looks for `macReplace.txt`, `nl_sn.txt`,
  `EthHWaddr.txt`, `panel_index.txt`, `screenReplace.txt`,
  `wifiConfiguration.txt`, `ZMEnvFile.txt`, `new_logo.jpg`, `bootvideo.mp4`,
  `bootanimation.zip`, `activate.txt`, `activate_nowindow.txt`,
  `autokeystone.txt`, `autotestmotor.txt`, `autotestvideo.txt` and
  `factorytest.txt` in the root of the stick and applies them (MAC, serial,
  panel index, boot branding, WiFi, and `VIRTUAL_RAM` in the U-Boot environment
  via `ZMEnvFile.txt`).

  **This is the real exposure in this package, not the telemetry.** The receiver
  is `exported=true`, fires on any mounted volume, and the service runs as uid
  `system` with `INSTALL_PACKAGES`, `MASTER_CLEAR`, `REBOOT`, `RECOVERY`,
  `WRITE_SECURE_SETTINGS` and 75 other grants. Anyone with physical access and a
  USB stick can rewrite this unit's MAC, serial number and boot branding, with
  no root, no adb and no prompt. Treat the USB port as a provisioning interface,
  because that is what the vendor shipped it as.
- **Factory test screens.** `MacActivity`, `SNActivity`, `FactoryActivity`,
  `MotorRotation`, `VideoActivity` (exported, intent
  `android.newlink.factory_video`), `ToastActivity`, `ZMEnvFileActivity`.
- **Factory-reset hook.** `ClearNotificationReceiver` on
  `MASTER_CLEAR_NOTIFICATION`, gated on `vendor.zy.power.fc.enable`.

Nothing else depends on it. Across all 21 vendor vdex files and the decompiled
APKs the only outside reference is `com.newlink.wtprovision`, and only to
`VideoActivity`. The "hardware interface" label this package used to carry in
`TECHNICAL_NOTES.md` was a guess and is wrong.

Do not disable it anyway. It is a uid-system app on the boot path, which is the
class of change that produced the brick in [BOOT_DEADLOCK.md](BOOT_DEADLOCK.md).
Block the hosts instead (section 5).

## 3. OTA: how it works and why it does not

The manifest URL is built from two build properties:

```
ro.zhiying.server=http://www.newlinksz.com/zyftp/ZYUpdate/default_5hxx/
ro.zhiying.update_url=netupdate/cq_5h000_t011_updateVer.xml
```

On 2026-09-14 that URL still answered. It offers `V1.0.1.4` (the device runs
`V1.0.0.8`), an MD5 and a package URL on `cdn.newlink-sz.com`. Plain HTTP, no
signature beyond the MD5. The package URL itself returns **404**, so the channel
is dead.

The only installer is `com.zhiying.settings`: `SystemUpdateActivity` shows a
dialog, `UpdateService` downloads to `data/cache/update.zip`, checks the MD5 and
calls `RecoverySystem.installPackage`. That app has no boot receiver, no alarm
and no scheduled job. `com.newlink.service` contains no firmware install code.
No `update.zip` or recovery command file exists on the device.

A `boot-recovery` BCB in `misc` booted the stock recovery image once on this
unit. `adb reboot recovery` did not write that BCB and instead booted Android.
Whether the vendor OTA installer writes a valid BCB or can apply a package is
untested. See [RECOVERY.md](RECOVERY.md).

## 4. Can Android be updated

No.

| Route | Why not |
|-------|---------|
| Vendor OTA | Package returns 404. Was an Android 9 build anyway. |
| GSI / Treble | `ro.treble.enabled=false`, `ro.vndk.lite=true`, 32-bit ARM. No maintained arm32 GSI exists past Android 10. |
| A/B or `update_engine` | Not present. |
| Recovery flash | U-Boot booted stock recovery once with a valid `boot-recovery` BCB. No Android update or restore was tested; see [RECOVERY.md](RECOVERY.md). |
| U-Boot USB upgrade | The bootloader has `loader_upgrade` and "USB mandatory upgrade" strings, so a HiSilicon field-flash path exists in principle. There is no firmware to feed it and no console to watch it. |
| Custom ROM | Kernel `4.9.127_s5` has no located GPL source; the display path needs vendor HALs plus per-unit panel calibration partitions. |

Security patch level stays at 2019-11-05. What can be kept current is user
space: the launcher and media apps, installed normally while the vendor gate is
off or through `/system/app` as a fallback. See [INSTALL_LOCKED.md](INSTALL_LOCKED.md).

## 5. Stopping the reporting

Block these names on the router, or in a DNS resolver the projector uses:

```
www.newlinksz.com
whois.pconline.com.cn
cdn.newlink-sz.com
```

Optional, only if the app-store screens are never wanted: `101.35.187.203` and
`121.40.159.114` (raw IPs in `wtprovision` and `zhiying.settings`).

A blocked lookup makes `MyServices` log an OkHttp failure and give up until the
next trigger. The activation flag is already persisted, so nothing user-visible
changes.

Editing `/system/etc/hosts` works too, but it is a root write to `/system`, so
stage it in `/data/local/tmp`, write with `su 0 sh -c "cat staged > target"` and
confirm with `sha256sum` (the `adb push` trap in [BOOT_BRANDING.md](BOOT_BRANDING.md)
applies to `/system` as well). The router is the simpler and reversible choice.

A per-app firewall such as AFWall+ (installed here as `dev.ukanth.ufirewall`)
cannot single out `com.newlink.service`. Firewalls of that kind filter by uid,
and this package runs as shared uid 1000 (`android.uid.system`) together with
27 other packages, including the framework, `com.android.providers.settings`,
the TV settings, `com.newlink.cast` and `com.hisilicon.miracast`. Cutting uid
1000 cuts all of them. Checked on 2026-11-29 with `dumpsys package` and
`pm list packages -U`.

`TOOLS.sh` does the hosts edit for you: ROOT, "Block vendor updates and
telemetry". It points the three names above at `0.0.0.0`, keeps a hash-checked
copy of the original in `./projector-backup-hosts-<timestamp>/`, verifies the
written file by hash and remounts `/` read-only. Run the same entry again to
take the block off; that gives back the original file byte for byte. Applied
to the reference unit on 2026-10-31: the three names resolve locally and
`www.google.com` still resolves normally. Rechecked on 2026-11-29: the three
entries are still in `/system/etc/hosts`, and `ping` on the device resolves
`www.newlinksz.com` and `whois.pconline.com.cn` to `127.0.0.1`. The two
raw IPs above are not covered by the hosts file.

## 6. Reproducing the audit

Read-only. Replace the address with the projector's.

```sh
D="192.168.50.229:5555"
adb -s $D shell getprop | grep -e zhiying -e persist.sys.authenticate -e persist.sys.date
adb -s $D shell "su 0 sh -c 'netstat -tunpW'"
adb -s $D shell dumpsys package com.newlink.service | grep -e INSTALL_PACKAGES -e RECOVERY -e REBOOT
adb -s $D pull /system/priv-app/NewLinkService/NewLinkService.apk .
apktool d NewLinkService.apk
rg -n 'http://' NewLinkService/smali --glob '*.smali'
curl -sI "http://cdn.newlink-sz.com/qiniu/ZYUpdate/5HXXX/5H000/CQ_5H000_T011/update.zip"
```

Traps met on the way, so nobody repeats them:

- HiSilicon APKs have no `classes.dex`; scan `oat/arm/*.vdex` with `strings`.
- The device logcat buffer covers only a few minutes, so "nothing in the log"
  is not evidence about a boot-time service.
- `dumpsys netstats` reports no per-uid rows on this build.
