#!/usr/bin/env bash
# Run against one already-connected ReDroid transport. No global logcat clear.
set -euo pipefail
fail() { printf '%s\n' "$*" >&2; exit 1; }
[[ $# == 2 ]] || fail 'Usage: bash check.sh 127.0.0.1:PORT OUTPUT_DIR'
[[ $1 =~ ^127\.0\.0\.1:[1-9][0-9]{0,4}$ && ${1##*:} -le 65535 ]] || fail 'Expected a loopback ADB port'
target=$1
out=$(cd "$2" && pwd)
device_adb() { timeout 60 adb -s "$target" "$@"; }
[[ $(device_adb get-state) == device ]] || fail "ADB must already be connected to $target"
[[ $(device_adb shell getprop ro.product.cpu.abi | tr -d '\r') == x86_64 ]] ||
    fail 'This test requires a native x86_64 Android system'
[[ $(device_adb shell getprop sys.boot_completed | tr -d '\r') == 1 ]] || fail 'Wait for Android to boot'

installed=
cleanup() {
    if [[ -n $installed ]]; then
        device_adb uninstall "$installed" >/dev/null || fail "Could not remove test package $installed"
        installed=
    fi
}
trap cleanup EXIT
for abi in x86_64 arm64-v8a; do
    case $abi in
        x86_64)    id=dev.xenoid.smoke.x86_64 ;;
        arm64-v8a) id=dev.xenoid.smoke.arm64 ;;
    esac
    apk="$out/$abi.apk"
    [[ -f $apk ]] || fail "Missing $apk"
    manifest=$(aapt dump badging "$apk")
    grep -Fq "package: name='$id' " <<<"$manifest" || fail "Wrong APK package for $abi"
    [[ $(unzip -Z1 "$apk" | grep '^lib/') == "lib/$abi/libprobe.so" ]] || fail "Wrong APK ABI for $abi"
    packages=$(device_adb shell pm list packages "$id" | tr -d '\r')
    if grep -Fxq "package:$id" <<<"$packages"; then
        fail "$id already exists. Use a fresh test device."
    fi
    # Require a fresh install and remove only the package created by this run.
    result=$(device_adb install "$apk" | tr -d '\r') || fail "Install failed for $id: $result"
    grep -Fxq 'Success' <<<"$result" || fail "Install failed for $id: $result"
    installed=$id
    details=$(device_adb shell dumpsys package "$id" | tr -d '\r')
    grep -Eq "^[[:space:]]*primaryCpuAbi=$abi[[:space:]]*$" <<<"$details" ||
        fail "Android did not select $abi for $id"
    seed=$(( (RANDOM << 9) ^ RANDOM ))
    expected=$(( (seed * 37 + 314159) ^ 74591 ))
    launch=$(device_adb shell am start -W -n "$id/dev.xenoid.smoke.Probe" --ei challenge "$seed" | tr -d '\r')
    grep -Fxq 'Status: ok' <<<"$launch" || fail "Failed to launch $id: $launch"
    matched=0
    for attempt in {1..20}; do
        logs=$(device_adb logcat -d -b main -v raw 'XenoidJNI:I' '*:S' | tr -d '\r')
        if grep -Fxq "$id $seed $expected" <<<"$logs"; then
            matched=1
            break
        fi
        sleep 0.5
    done
    [[ $matched == 1 ]] || fail "$abi failed JNI execution. Inspect AndroidRuntime and linker errors."
    printf 'PASS %s primaryCpuAbi=%s challenge=%s JNI=%s\n' "$id" "$abi" "$seed" "$expected"
    cleanup
done
