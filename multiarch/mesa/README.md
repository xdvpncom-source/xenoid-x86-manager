# Android x86_64 Mesa DS and YUV build

This is a developer cross-build for the Xenoid CPU renderer. It uses the
released DS overlay, Mesa 25.2.8 and the manager's original YUV import patch.
It builds llvmpipe and Lavapipe for Android API 33 with LLVM 20.1.6's X86
backend. None of the ARM64 binary deltas or release manifests are reused.
There is no device access, image modification or runtime selection.

## Build host

Use a separate Linux x86_64 build directory outside the checkout. Plan for
about 20 GiB of available disk space **after** installing the NDK, 4 cores and
8 GiB of available RAM for two jobs. These are planning estimates. Use
`--jobs 1` for a smaller host. The bootstrap includes a native TableGen
build and the separate Android LLVM build. Allow several hours. Keep at least
2 GiB free throughout as directed by the upstream recipe. The script checks
this reserve before long build steps. Watch free space during each step.

For a fresh Ubuntu 24.04 host, install build dependencies as appropriate.
Use a normal user for the cross-build and the virtual environment.

```sh
sudo apt-get update
sudo apt-get install --no-install-recommends build-essential ca-certificates curl \
    python3-venv python3-dev cmake ninja-build bison flex pkg-config patch zlib1g-dev xz-utils
mkdir -p "$HOME/xenoid-build"
cd "$HOME/xenoid-build"
python3 -m venv tools
. tools/bin/activate
python -m pip install meson==1.8.3 Mako==1.3.10 packaging==25.0 PyYAML==6.0.2 ninja==1.13.0
```

The V2 sources supply glslang 16.6.0, libdrm 2.4.123 and LLVM's common
CMake modules. Obtain the other source inputs once. The build rechecks their
SHA-256 hashes and runs with Meson downloads disabled. Keep the original
source archives and notices. No credentials are needed.

```sh
set -eu
RELEASES=https://github.com/xdvpncom-source/xenoid-arm64-manager/releases/download
curl -fL --retry 3 "$RELEASES/rootfs-graphics-addon-v2/xenoid-rootfs-graphics-sources-licenses.tar.gz" -o v2.tar.gz
curl -fL --retry 3 "$RELEASES/rootfs-graphics-cpu-vulkan-ds/xenoid-cpu-pair-ds-sources.tar.xz" -o ds.tar.xz
curl -fL --retry 3 https://github.com/llvm/llvm-project/releases/download/llvmorg-20.1.6/llvm-20.1.6.src.tar.xz -o llvm.tar.xz
sha256sum -c - <<'SUMS'
2cb5318cb18e617d8f45769c116a3441e288d05cc99f60ccc59b1a2621b00de9  v2.tar.gz
0e2e61136403d0c13c32b80a7d59c17f050dad11a927a8a0405e71d925b3f20d  ds.tar.xz
f09e304ca98bb809f492ec34f94f587361b4b0d06ed783fb3a41e7fb218e47a1  llvm.tar.xz
SUMS
```

Set `REPO` to your absolute checkout path and `ANDROID_NDK_HOME` to the
Android NDK 27.2.12479018 root. Copy the original Android 13 amd64
`/system/lib64/libcutils.so` into the build directory following the
[NDK graphics instructions](../native-graphics/README.md). Its required
SHA-256 is `12592627400c94af6d4b9443d6c40aab8bca7871db1ee20a7201913b3afc34e0`.
Start each build in a new private directory using its real path. Keep the
logs outside the workspace. Keep the original build inputs available.

```sh
python -IB "$REPO/multiarch/mesa/build.py" --ndk "$ANDROID_NDK_HOME" \
    --base v2.tar.gz --ds ds.tar.xz --plan --out "$PWD/recipe-check"

python -IB "$REPO/multiarch/mesa/build.py" --ndk "$ANDROID_NDK_HOME" \
    --base v2.tar.gz --ds ds.tar.xz --llvm llvm.tar.xz --libcutils libcutils.so \
    --jobs 1 --out "$PWD/android-x86_64" > build.log 2>&1
```

## Retry a failed compilation

A caught compilation failure can leave a one-use checkpoint. Wait for the
original process to exit and check the end of its log for
`Retry this same build with --resume` followed by a SHA-256 digest.
Set `CHECKPOINT` to that exact value from your own log and use the same
workspace, account, checkout, virtual environment, toolchain and inputs.
You can reduce `--jobs` if memory pressure caused the failure.

```sh
python -IB "$REPO/multiarch/mesa/build.py" --ndk "$ANDROID_NDK_HOME" \
    --base v2.tar.gz --ds ds.tar.xz --llvm llvm.tar.xz --libcutils libcutils.so \
    --jobs 1 --out "$PWD/android-x86_64" --resume "$CHECKPOINT" > retry.log 2>&1
```

The script locks the workspace and checks its owner, permissions and
identity, original release hashes, tool fingerprints, generated shell
recipes and the complete failed build tree, including CMake and Ninja
state. It verifies the source tree produced by the original zero-fuzz
patch and reruns the YUV host checks before restarting the build commands.
CMake and Ninja decide which previous objects can be reused. A later
failure needs its own digest from the new log.

Use this only for private builds you started yourself. A digest detects
changes relative to your log and cannot authenticate another person's
workspace. The script refuses changed files, output links and concurrent
use. Pinned relative source links must stay inside the source tree.
If there is no usable digest, start in a fresh directory. This includes
older builds, hard process kills and failures outside compilation.
Keep an older active build running. It cannot acquire a checkpoint
retroactively.

Run `python3 -IB multiarch/mesa/test_build.py -v` from the checkout root to
test the retry safeguards offline. The tests use temporary workspaces and
local fixtures. They require no NDK, source downloads or running Android.

## Interpretation

- `--plan` verifies the two release archives, the four bundled source hashes,
  the DS file inventory, the local YUV sources, script syntax and agreement of
  V2 and DS Meson feature options. No LLVM library or renderer is built.
- A full run checks the matching producer and consumer header, builds the
  optional gralloc HAL and 11 probes, runs the host metadata and YUV import
  checks, and reapplies patch 0010 to the complete DS overlay with zero fuzz.
  The original V2 CMake and Meson recipes keep the LLVM TargetData fallback,
  undefined-symbol rejection and Android stub link configuration.
  Meson also generates the x86_64 ICD descriptor. Its runtime install runs
  under a private DESTDIR to remove intermediate build RUNPATH entries.
  Only the six named Mesa and libdrm DSOs enter the library inventory from
  that staging area. No shared libraries are installed on the host.
- On successful compilation, `libraries/` contains the eight linked libraries
  and `probes/` also includes both YUV test programs. The top-level
  `report.json` records hashes after ELF architecture, dependencies, SONAMEs,
  required exports and linear gralloc lookup checks. A partial build directory
  without that report is unverified. The nested `probes/report.json` describes
  only the earlier allocator and probe build.
- The library checks allow listed Android platform dependencies by SONAME.
  Their actual availability in Android linker namespaces, function resolution
  and runtime behavior require guest testing. No result authorizes importing
  this as the original 27-file ARM64 graphics package. A separate x86_64
  manifest, base image preconditions, integration with the matching allocator
  and live GLES, Vulkan, YUV, WebView and rollback tests are still required.
  Both `runtime_tested` and `application_qualified` stay false.
