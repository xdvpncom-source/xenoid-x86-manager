# Xenoid Android x86_64 input and pre-init tools

This offline recipe builds the original Android input client and service,
the direct-I/O pivot executable, and the cold-start metadata helper. It
does not install a service, mount a filesystem or change a device profile.

| Output | Target | Source |
|---|---|---|
| `xenoid-input` | Android API 21, PIE | Pinned upstream `native/xenoid-input/xenoid_input.c` |
| `xenoid-pivot` | Android API 29, static | Fleet `nativebundle/source/native/xenoid-pivot/xenoid_pivot.c` |
| `xenoid-cold-seed` | Android API 29, static | Fleet `nativebundle/source/native/xenoid-profile-runtime/cold_seed.c` |

Use Android NDK **27.2.12479018** on a Linux x86_64 or macOS build host.
Set `ANDROID_NDK_HOME` to the NDK directory and `ARCHIVE` to the
[pinned upstream archive](https://codeload.github.com/Umiade/xenoid/tar.gz/c07e56b4aef8cd7e4d56eed11c84781369d29997).
The recipe verifies SHA-256 for the archive and each production input, then
compiles in a new directory outside the checkout. It rejects unexpected ELF
architectures, API levels, linkers and shared-library dependencies.

From the repository root, run these checks.

```bash
out=$(mktemp -d)/core
python3 -I -B multiarch/native-core/build.py --archive "$ARCHIVE" --out "$out"
python3 -I -B multiarch/native-core/build.py --inspect "$out"
python3 -B nativebundle/source/scripts/test-cold-seed-native.py
```

`report.json` records file hashes and build details. The last command runs
the existing host tests with a temporary synthetic profile. It requires a
host C compiler with AddressSanitizer and UndefinedBehaviorSanitizer.

## Device checks

On the ADB host, set `target` to the assigned loopback ADB address of a
connected test device and `out` to the verified build directory. Use Bash
and run the following as a single block. It uses a fresh temporary guest
directory, requires no root access and removes its files on exit.

```bash
(
  set -eu
  [[ $target =~ ^127\.0\.0\.1:[1-9][0-9]{0,4}$ ]]
  dev() { adb -s "$target" "$@"; }
  guest=$(dev shell mktemp -d /data/local/tmp/xenoid-check.XXXXXXXX | tr -d '\r')
  [[ $guest =~ ^/data/local/tmp/xenoid-check\.[a-zA-Z0-9]{8}$ ]]
  files=(xenoid-input xenoid-pivot xenoid-cold-seed test-input test-loop-direct-io check.sh)
  cleanup() {
    for f in "${files[@]}"; do dev shell rm -f "$guest/$f"; done
    dev shell rmdir "$guest"
  }
  trap cleanup EXIT
  for f in "${files[@]}"; do
    dev push "$out/$f" "$guest/$f"
    dev shell chmod 700 "$guest/$f"
  done
  dev shell sh "$guest/check.sh"
)
```

The harness checks all three production executables' argument handling.
The `test-input` fixture invokes Xenoid's own tap and swipe handlers and
inspects the resulting Linux input events in an anonymous memory file.
The `test-loop-direct-io` fixture exercises seven paths with simulated
loop devices. Neither test sends input to a screen or associates a real
loop device. Production use still needs separate checks for Android init
service ownership, InputReader mapping and real filesystem startup.
