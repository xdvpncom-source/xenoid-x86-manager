# Build the Xenoid HALs for Android 13 x86_64

This recipe calls the four original [Xenoid build scripts](https://github.com/Umiade/xenoid/tree/c07e56b4aef8cd7e4d56eed11c84781369d29997/scripts)
with their existing `x86_64` target. It applies the manager's [RIL source](../../nativebundle/source/native/xenoid-ril/xenoid_ril.c)
and selects the two amd64 platform library checksums in an isolated copy of
the original resolver. The original source tree and ARM64 pins stay unchanged.

The build runs AIDL from Android SDK Build Tools 35.0.0 against the upstream
interface definitions and uses NDK 27.2.12479018 to compile the generated C++
and original service implementations. It retains the upstream AIDL generation
flags, package versions, hashes, compiler settings and artifact checks.

| Component | Target API | Generated C++ files | Runtime artifact |
| --- | ---: | ---: | --- |
| Sensors | 29 | 12 | `xenoid-sensorshal` |
| Camera provider | 30 | 166 | `android.hardware.camera.provider-service-aidl` |
| Radio configuration | 30 | 11 | `android.hardware.radio.config-service.xenoid` |
| Radio interface layer | 30 | C source | `libxenoid-ril.so` and `xenoid-ril-profile-test` |

## Prepare inputs

Run from the root of a full checkout. Use Python 3.10 or later, Bash and an
Android SDK with the two versions above under `$ANDROID_HOME`. The services
need symbols absent from the NDK's link stubs. The following commands obtain
those libraries from a stopped container using the [amd64 image pin](../image.txt).
Skip this step if you have the matching archive and two libraries already.

```bash
set -eu
work=$(mktemp -d)
mkdir -m 0700 "$work/libs"
commit=c07e56b4aef8cd7e4d56eed11c84781369d29997
curl --proto '=https' --proto-redir '=https' -fsSL --max-filesize 12000000 \
  "https://codeload.github.com/Umiade/xenoid/tar.gz/$commit" -o "$work/upstream.tar.gz"
(
  image=$(cat multiarch/image.txt)
  docker pull --platform linux/amd64 "$image"
  cid=$(docker create --platform linux/amd64 "$image")
  trap 'docker rm -v "$cid" >/dev/null' EXIT
  for lib in libbinder_ndk.so libcamera_metadata.so; do
    docker cp -L "$cid:/system/lib64/$lib" "$work/libs/$lib"
  done
)
```

The build verifies all three SHA-256 digests before running any upstream
scripts and seeds a temporary, private copy of the platform library cache.

| Input | SHA-256 |
| --- | --- |
| `upstream.tar.gz` | `f6e08f92d8bdd369ffa25e92a2e16591b9677fff986f3685b2e03e5b322e46de` |
| `libbinder_ndk.so` | `ccfaa96b449bda79b036fbb94a3a2d30294e792582f2ff3f9fb95b82881bf87e` |
| `libcamera_metadata.so` | `6c381c47248a07d262b1cf372c8bf98da932cbbbe197e07f880ec4f9764c89bc` |

## Build and repeat checks

For an offline build, set `work` to an existing directory containing
`upstream.tar.gz` and `libs/`. Choose a fresh output directory outside the
checkout. Both commands work without network access.

```bash
python3 -I -B multiarch/native-hal/build.py --sdk "$ANDROID_HOME" --jobs 4 \
  --archive "$work/upstream.tar.gz" --libs "$work/libs" --out "$work/hal"
python3 -I -B multiarch/native-hal/build.py --sdk "$ANDROID_HOME" --inspect "$work/hal"
```

Outputs use the original `native/xenoid-*/` paths under the chosen directory.
They include the five ELF files, four VINTF fragments, camera media profile and
a `report.json` with digests, dependencies, toolchain versions and AIDL source
counts. Inspection uses `llvm-readelf` to verify x86_64 ELF64, Android linker
paths, Binder service imports, camera metadata linkage and the RIL entry point.
The second command also compares every output with the original build report.

## Runtime scope

This builder performs no installation, Binder registration or device changes.
The three services attempt registration when started, including when invoked
with `--help`. Use a dedicated test image for service registration and Android
framework tests. Successful ELF checks alone cannot establish camera capture,
sensor event delivery or radio operation.

The standalone `xenoid-ril-profile-test` only parses one local test file.
It expects an Android x86_64 process and a synthetic profile in Xenoid's
version 1 wire format. A valid input returns zero. An empty file returns
4 and a malformed payload returns 7.
