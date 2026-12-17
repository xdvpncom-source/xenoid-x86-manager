#!/usr/bin/env bash
# Offline build on Ubuntu 24.04. A temporary signing key lives only for this run.
set -euo pipefail
umask 077
[[ $# == 1 && -n $1 ]] || { echo "Usage: bash build.sh OUTPUT_DIR" >&2; exit 2; }
src=$(cd "$(dirname "$0")" && pwd)
mkdir -p -- "$1"
out=$(cd "$1" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT

framework=${ANDROID_FRAMEWORK_RES:-/usr/share/android-framework-res/framework-res.apk}
[[ -r $framework ]] || { echo "Missing framework-res.apk. Install android-framework-res." >&2; exit 1; }
for tool in clang ld.lld java keytool aapt apksigner zip unzip; do
    command -v "$tool" >/dev/null || { echo "Missing $tool" >&2; exit 1; }
done
if command -v smali >/dev/null; then
    assembler=(smali)
else
    assembler=(java -cp '/usr/share/java/*' org.jf.smali.Main)
fi
"${assembler[@]}" assemble --api 24 -o "$tmp/classes.dex" "$src/Probe.smali"
keytool -genkeypair -noprompt -storetype PKCS12 -keystore "$tmp/probe.p12" \
    -alias smoke -storepass ephemeral -keyalg RSA -keysize 2048 -validity 2 \
    -dname 'CN=Xenoid disposable JNI test'

for abi in x86_64 arm64-v8a; do
    case $abi in
        x86_64)    target=x86_64-linux-android24; id=dev.xenoid.smoke.x86_64 ;;
        arm64-v8a) target=aarch64-linux-android24; id=dev.xenoid.smoke.arm64 ;;
    esac
    mkdir -p "$tmp/lib/$abi"
    clang --target="$target" -std=c11 -O2 -ffreestanding -fPIC -nostdlib -shared \
        -fuse-ld=lld -Wl,-z,defs,-soname,libprobe.so,-z,max-page-size=16384 \
        -o "$tmp/lib/$abi/libprobe.so" "$src/probe.c"
    cat > "$tmp/AndroidManifest.xml" <<MANIFEST
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
          package="$id" android:versionCode="1" android:versionName="1">
  <uses-sdk android:minSdkVersion="24" android:targetSdkVersion="28" />
  <application android:label="Xenoid JNI $abi" android:allowBackup="false"
               android:extractNativeLibs="true">
    <activity android:name="dev.xenoid.smoke.Probe" android:exported="true" />
  </application>
</manifest>
MANIFEST
    aapt package -f -M "$tmp/AndroidManifest.xml" -I "$framework" -F "$tmp/$abi-unsigned.apk"
    (cd "$tmp" && zip -q "$abi-unsigned.apk" classes.dex "lib/$abi/libprobe.so")
    apksigner sign --ks "$tmp/probe.p12" --ks-pass pass:ephemeral \
        --out "$tmp/$abi.apk" "$tmp/$abi-unsigned.apk"
    apksigner verify "$tmp/$abi.apk"
    # Fail if the second APK accidentally includes the first ABI as a fallback.
    libs=$(unzip -Z1 "$tmp/$abi.apk" | grep '^lib/')
    [[ $libs == "lib/$abi/libprobe.so" ]] || { echo "Unexpected native libraries: $libs" >&2; exit 1; }
    mv -f "$tmp/$abi.apk" "$out/$abi.apk"
    echo "Built and verified $out/$abi.apk ($id)"
done
