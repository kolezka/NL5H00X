#!/bin/bash
# Exercise the backup entry point, not its helpers, with distinct partitions.
set -eu
root=$(cd "$(dirname "$0")/../.." && pwd)
fake=${PT_FAKE_ADB_CANONICAL:-"$root/tests/fake-adb/adb"}
export PATH="${fake%/*}:$PATH"
[[ $(command -v adb) == "$fake" ]] || exit 2
work=$(mktemp -d)
trap 'if [[ $? == 0 ]]; then rm -rf "$work"; else echo "Evidence: $work"; fi' EXIT
export FAKE_ADB_STATE="$work/device" BACKUP_DIR="$work/backup" FAKE_ADB_SU_MODE=piped
blocks="$FAKE_ADB_STATE/partitions"
platform="$blocks/platform/soc/f9830000.emmc/by-name"
mkdir -p "$platform" "$blocks/by-name" "$BACKUP_DIR" "$FAKE_ADB_STATE/sdcard"
printf 'whole device' > "$FAKE_ADB_STATE/blockdev"
printf 'bootloader!!' > "$blocks/mmcblk0p1"
printf 'wrong number' > "$blocks/mmcblk0p9"
printf 'ANDROID!test' > "$blocks/mmcblk0p13"
printf 'system bytes' > "$blocks/mmcblk0p20"
ln -s ../mmcblk0p13 "$blocks/by-name/boot"
passes=0 failures=0
check() {
    local label="$1"; shift
    if "$@"; then
        printf 'PASS: %s\n' "$label"
        passes=$((passes + 1))
    else
        printf 'FAIL: %s\n' "$label"
        failures=$((failures + 1))
    fi
}
backup() { "$BASH" "$root/nl5h00x" backup > "$work/$1.log" 2>&1; }
backup control
check 'control: staged system pull succeeds' cmp "$blocks/mmcblk0p20" "$BACKUP_DIR/system.img"
check 'boot comes from the named alias, not p1 or p9' cmp "$blocks/mmcblk0p13" "$BACKUP_DIR/boot.img"

rm "$blocks/by-name/boot"
ln -s ../../../../mmcblk0p13 "$platform/boot"
export BACKUP_DIR="$work/pull-failure" FAKE_ADB_PULL_FAIL_TARGET=/sdcard/temp_backup.img
backup recover
check 'native pull diagnostic reaches the log' grep -Fq 'adb: simulated pull failure' "$work/recover.log"
check 'platform-only boot alias survives a failed pull' cmp "$blocks/mmcblk0p13" "$BACKUP_DIR/boot.img"
check 'system survives a failed pull' cmp "$blocks/mmcblk0p20" "$BACKUP_DIR/system.img"
check 'staged image removed' test ! -e "$FAKE_ADB_STATE/sdcard/temp_backup.img"

export BACKUP_DIR="$work/corrupt" FAKE_ADB_PULL_CORRUPT_TARGET="$FAKE_ADB_PULL_FAIL_TARGET"
unset FAKE_ADB_PULL_FAIL_TARGET
backup corrupt
check 'same-size corruption is reported' grep -Fq 'SHA-256 does not match' "$work/corrupt.log"
check 'same-size corruption is not published' test ! -e "$BACKUP_DIR/system.img"

export BACKUP_DIR="$work/neither" FAKE_ADB_NO_EXEC_OUT=1 FAKE_ADB_PULL_FAIL_TARGET="$FAKE_ADB_PULL_CORRUPT_TARGET"
unset FAKE_ADB_PULL_CORRUPT_TARGET
mkdir "$BACKUP_DIR"
cp "$blocks/mmcblk0p1" "$BACKUP_DIR/boot.img"
rm "$platform/boot"
backup unavailable
check 'no named boot: old bootloader is not offered as Android boot' test ! -e "$BACKUP_DIR/boot.img"
check 'old bootloader retained for inspection' cmp "$blocks/mmcblk0p1" "$BACKUP_DIR"/boot.img.unverified.*
check 'both transports failed: no partial system image' test ! -e "$BACKUP_DIR/system.img"
check 'optional partition failures still permit a complete full-device image' cmp "$FAKE_ADB_STATE/blockdev" "$BACKUP_DIR/full-system-backup.img"
printf 'partition-backup: passed=%d failed=%d\n' "$passes" "$failures"
exit "$((failures != 0))"
