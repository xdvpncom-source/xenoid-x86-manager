#!/system/bin/sh
# Run as Android shell in an isolated temporary directory on a test device.
set -eu
cd "$(dirname "$0")"
[ "$(getprop ro.product.cpu.abi)" = x86_64 ] && [ "$(id -u)" = 2000 ] || exit 2
./load ./gralloc.redroid.so HMI
./load ./hwcomposer.profile.so HMI
./load ./libgui_pacer.so _ZN7android19BufferQueueProducerD1Ev
./load ./libxenoid-ril.so RIL_Init
for service in android.hardware.camera.provider-service-aidl android.hardware.radio.config-service.xenoid xenoid-sensorshal; do
    deps=$(/system/bin/linker64 --list "$PWD/$service")
    echo "$deps" | grep -q 'libbinder_ndk.so'
    echo "PASS dependency resolution $service"
done
rc=0
./xenoid-ril-profile-test /dev/null || rc=$?
[ "$rc" = 4 ] || { echo "unexpected RIL empty file status $rc"; exit 1; }
echo 'PASS empty RIL input rejected'
