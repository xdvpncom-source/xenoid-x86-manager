# Android x86_64 graphics build for developers

Run this separate build from a full checkout of the manager. It produces three
shared libraries and an inspection report outside the checkout. The installer
does not run this build or deploy the results.

| File | Source | Required symbols |
| --- | --- | --- |
| `gralloc.redroid.so` | [Pinned Xenoid gralloc](https://github.com/Umiade/xenoid/tree/c07e56b4aef8cd7e4d56eed11c84781369d29997/native/xenoid-gralloc) | `HMI` |
| `hwcomposer.profile.so` | [Manager display wrapper](../../nativebundle/source/native/xenoid-profile-runtime/hwcomposer_wrapper.c) | `HMI` |
| `libgui_pacer.so` | [Manager frame pacer](../../nativebundle/source/native/xenoid-frame-pacer/pacer.cpp) | `queueBuffer` and both BufferQueueProducer destructor symbols |

## Inputs

Use Python 3.10 or later and Android NDK **27.2.12479018** on a supported Linux
x86_64 or macOS build host. Set `ANDROID_NDK_HOME` to that NDK. The Android 13
target uses the existing API 29 compiler baseline. No Android or Docker runtime
is required for compilation if both pinned inputs are already available.

Gralloc links against `ashmem_create_region` in the image's own x86_64
`/system/lib64/libcutils.so`. This platform library is an external build input.
Keep the local copy outside the checkout. The script checks the following
SHA-256 digests before using either input.

| File | SHA-256 |
| --- | --- |
| `upstream.tar.gz` | `f6e08f92d8bdd369ffa25e92a2e16591b9677fff986f3685b2e03e5b322e46de` |
| `libcutils.so` | `12592627400c94af6d4b9443d6c40aab8bca7871db1ee20a7201913b3afc34e0` |

If you need to obtain the inputs, the following commands copy the library from
a new **stopped** container using the exact [amd64 image pin](../image.txt).
The container is removed at the end of the subshell.

```bash
set -eu
work=$(mktemp -d)
commit=c07e56b4aef8cd7e4d56eed11c84781369d29997
curl --proto '=https' --proto-redir '=https' -fsSL --max-filesize 12000000 \
  "https://codeload.github.com/Umiade/xenoid/tar.gz/$commit" -o "$work/upstream.tar.gz"
(
  image=$(cat multiarch/image.txt)
  docker pull --platform linux/amd64 "$image"
  cid=$(docker create --platform linux/amd64 "$image")
  trap 'docker rm -v "$cid" >/dev/null' EXIT
  docker cp -L "$cid:/system/lib64/libcutils.so" "$work/libcutils.so"
)
```

## Build and inspect

For offline builds set `work` to the directory holding the two inputs. Use a
fresh output path on each build. Both commands run without network access.

```bash
python3 -I -B multiarch/native-graphics/build.py \
  --archive "$work/upstream.tar.gz" --libcutils "$work/libcutils.so" \
  --out "$work/graphics-x86_64"
python3 -I -B multiarch/native-graphics/build.py --inspect "$work/graphics-x86_64"
```

The builder reads only the six named gralloc files from the verified archive
and uses the unmodified manager sources. It links with `-z defs`, strips the
objects and runs the NDK's `llvm-readelf` on each one. The checks cover ELF64,
x86_64, shared-object type, the original SONAME, exported symbols and required
runtime dependencies. The display wrapper retains its `hwcomposer.raven.so`
SONAME. `--inspect` repeats the ELF checks and compares all three objects with
`report.json`, including byte counts and SHA-256 digests.

The report covers compilation and static inspection only. Android linker
namespace access, buffer allocation, display composition and actual frame
timing require runtime tests. The build leaves both Android images and the
ARM64 release untouched.
