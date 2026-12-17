#!/system/bin/sh
# Run from inside a disposable Android 13 x86_64 guest, as shell or root.
set -eu
cd "$(dirname "$0")"
[ "$(getprop ro.product.cpu.abi)" = x86_64 ] || { echo "Expected Android x86_64" >&2; exit 1; }

# Exercise argument errors only. Never invoke serve, pivot_root or seed --init.
expect_exit() {
    expected=$1
    shift
    actual=0
    "$@" >/dev/null 2>&1 || actual=$?
    if [ "$actual" -ne "$expected" ]; then
        echo "$1 exited $actual, expected $expected" >&2
        exit 1
    fi
}
expect_exit 64 ./xenoid-input
expect_exit 2 ./xenoid-pivot
if [ "$(id -u)" = 0 ]; then
    expect_exit 2 ./xenoid-cold-seed
else
    expect_exit 1 ./xenoid-cold-seed
fi
echo "PASS three Android x86_64 entry points"
./test-input
for n in 0 1 2 3 4 5 6; do
    rc=0
    log=$(./test-loop-direct-io "$n" 2>&1) || rc=$?
    case "$n" in
        0|1) [ "$rc" = 0 ] && echo "$log" | grep -q '^VERIFIED$' || exit 1 ;;
        *) [ "$rc" = 1 ] || exit 1
           if echo "$log" | grep -q '^VERIFIED$'; then exit 1; fi ;;
    esac
    if echo "$log" | grep -q '^DETACH_OWNED$'; then
        [ "$n" -ge 3 ] || exit 1
    else
        [ "$n" -lt 3 ] || exit 1
    fi
done
echo "PASS loop direct I/O, 7 simulated ioctl cases"
