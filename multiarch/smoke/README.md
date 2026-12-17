# Prove ARM64 app execution on x86_64 Android

Run this test on a freshly booted **test** device once a managed amd64
runtime is available. The initial base-image tests used a separate test
container. Repeat both probes after the complete Xenoid image boots. It installs and launches two small local apps, one at a time.
Both use the same Activity and C function. Each APK contains exactly one
native library, either x86_64 or arm64-v8a.

On Ubuntu 24.04, install the build and verification tools once.

```bash
sudo apt-get install clang lld aapt apksigner android-framework-res libsmali-java default-jdk-headless zip unzip adb
```

From the repository root, build both APKs into a new private directory.
The build is offline and requires no Android SDK or NDK. It generates a
temporary signing key and deletes it on exit.

```bash
out=$(mktemp -d)
bash multiarch/smoke/build.sh "$out"
```

Read the test device's assigned loopback ADB target from Fleet and ensure
it is connected. Use the same ADB server and account for the check.
Replace `1` with the test device ID if needed.

```bash
sudo -H xenoid-fleet run 1 -- adb connect
target=$(sudo -H xenoid-fleet run 1 -- status | python3 -c 'import json,sys; print(json.load(sys.stdin)["instance"]["adbTarget"])')
sudo -H bash multiarch/smoke/check.sh "$target" "$out"
```

Expect a `PASS` line for each ABI and a zero exit status. The script checks
the APK contents and Android's selected `primaryCpuAbi`. It then sends a
fresh integer to the Activity and compares the JNI result in logcat with
the value computed independently on the host. A passing arm64-v8a result
demonstrates actual translation for this library. Test your own APKs to
check compatibility with their graphics, native libraries and services.

The script preserves existing log buffers and refuses to replace either
test package. It uninstalls each probe it installed, including on error.
If the session is interrupted, check for `dev.xenoid.smoke.x86_64` and
`dev.xenoid.smoke.arm64` before rerunning. The two APKs remain in `$out`.

## Native service link check

This optional test resolves shared libraries and inspects three AIDL service
executables. It never registers a replacement service. Use the private folders
from the [graphics](../native-graphics/README.md) and [HAL](../native-hal/README.md)
builds. Set `graphics` to the graphics output directory and `hal` to the
HAL output directory containing `native/`. Use the x86_64 Linux NDK on the
test host and set `target` to the connected device's loopback ADB address.

```bash
(
  set -euo pipefail
  [[ $target =~ ^127\.0\.0\.1:[1-9][0-9]{0,4}$ ]]
  serial() { timeout 45 adb -s "$target" "$@" </dev/null; }
  [[ $(serial shell id -u) == 2000 ]]
  tmp=$(mktemp -d)
  guest=
  cleanup() {
    if [[ $guest =~ ^/data/local/tmp/xnd\.[a-zA-Z0-9]+$ ]]; then
      serial shell rm -rf "$guest"
    fi
    rm -rf -- "$tmp"
  }
  trap cleanup EXIT
  "$ANDROID_NDK_HOME/toolchains/llvm/prebuilt/linux-x86_64/bin/x86_64-linux-android33-clang" \
      -Wall -Werror -fstack-protector-strong multiarch/smoke/load.c -ldl -o "$tmp/load"
  cp multiarch/smoke/native.sh "$graphics"/{gralloc.redroid.so,hwcomposer.profile.so,libgui_pacer.so} \
      "$hal"/native/xenoid-ril/{libxenoid-ril.so,xenoid-ril-profile-test} \
      "$hal"/native/xenoid-camerahal/android.hardware.camera.provider-service-aidl \
      "$hal"/native/xenoid-radio-config/android.hardware.radio.config-service.xenoid \
      "$hal"/native/xenoid-sensorshal/xenoid-sensorshal "$tmp/"
  guest=$(serial shell mktemp -d /data/local/tmp/xnd.XXXXXXXX)
  [[ $guest =~ ^/data/local/tmp/xnd\.[a-zA-Z0-9]+$ ]]
  serial push "$tmp/." "$guest/"
  serial shell sh "$guest/native.sh"
)
```

Dependency resolution from a shell process covers only that process's
linker namespace. Android service domains, SELinux policy, boot ordering,
camera operation and sensors require independent runtime checks.
