#!/usr/bin/env python3
r"""Offline build of the optional Xenoid linear allocator and graphics probes.

Run this script with Python 3.11+, an NDK 27.2.12479018 directory and the
same pinned ReDroid amd64 libcutils.so as multiarch/native-graphics. Obtain
the two source archives from xdvpncom-source/xenoid-arm64-manager releases.

  rootfs-graphics-addon-v2/xenoid-rootfs-graphics-sources-licenses.tar.gz
  rootfs-graphics-cpu-vulkan-ds/xenoid-cpu-pair-ds-sources.tar.xz

  python3 -IB multiarch/port/mesa.py --ndk "$ANDROID_NDK_HOME" \
    --libcutils /path/to/libcutils.so --base /path/to/v2.tar.gz \
    --ds /path/to/ds.tar.xz --out /path/to/new-directory

Requires host bash, patch, cc and c++. The host checks cover the allocator
contract and patched YUV import bounds. This builds no Mesa drivers, installs
nothing and never creates a graphics receipt. For the renderer itself see
addons/rootfs-graphics/mesa-yuv/README.md. Its published driver deltas are
ARM64 only. A separate Android x86_64 LLVM 20.1.6 build with X86 support, a
complete cross build, new manifest and live validation are still required.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[2]
BASE = "2cb5318cb18e617d8f45769c116a3441e288d05cc99f60ccc59b1a2621b00de9"
DS = "0e2e61136403d0c13c32b80a7d59c17f050dad11a927a8a0405e71d925b3f20d"
MESA = "097842f3e49d996868b38688db87b006f7d4541e93ce86d2f341d8b3e7be7c93"
HEADER = "b7c9076e5c441d0839dcf827e31ba179a560347453196928fdca39c392da7157"
YUV = {
    "0010-android-yuv-import.patch": "d3a70c5c9e2d5967197e07993145c223c367a2897ca89196364e3287d617ed78",
    "check_import.py": "411b79251f843ec922b81efb1b778ef39fb8ff6fc9d3234ea4392a2a667259cb",
    "layout.c": "4d76db02cc64354b0f66f14e0a76814fce934c0419835b1a93226a56d7719a34",
    "vk-smoke.c": "fda2e32b7942e81f3b72d5be7182c80dcaa09d138f7a6fc00a60bd0c641c3c9e",
}
PROBES = ("graphics-probe", "vulkan-probe", "vulkan-stage-readback-probe",
          "vulkan-sync-fd-probe", "vulkan-ahb-image-probe", "vulkan-msaa8-probe",
          "vulkan-etc2-sampling-probe", "vulkan-astc-sampling-probe", "vulkan-etc2-mip-probe")
STUBS = tuple("include/android_stub/" + d + "/" for d in ("hardware", "cutils", "system", "nativebase"))
MESA_FILES = ("src/gallium/drivers/llvmpipe/lp_texture.c", "src/gallium/frontends/dri/dri2.c",
              "src/util/u_gralloc/u_gralloc_fallback.c", "src/util/u_gralloc/xenoid_linear_gralloc.h")


def checked(path, expected):
    if not path.is_file() or path.stat().st_size > 50_000_000:
        raise ValueError(f"Missing or oversized input {path.name}")
    contents = path.read_bytes()
    if hashlib.sha256(contents).hexdigest() != expected:
        raise ValueError(f"Unexpected digest for {path.name}")
    return contents


def select(data, root, prefix, files, directories=()):
    """Read only the selected ordinary source files from a pinned tarball."""
    with tarfile.open(fileobj=io.BytesIO(data), mode="r|*") as archive:
        for entry in archive:
            if not entry.name.startswith(prefix) or entry.isdir():
                continue
            name = entry.name[len(prefix):]
            if name not in files and not name.startswith(directories):
                continue
            if (not entry.isfile() or Path(name).is_absolute() or ".." in Path(name).parts
                    or entry.size > 50_000_000):
                raise ValueError("Unexpected source entry")
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(entry) as src, path.open("xb") as dst:
                dst.write(src.read())


def replace(path, old, new, count=1):
    contents = path.read_text()
    if contents.count(old) != count:
        raise ValueError(f"Unexpected target in {path.name}")
    path.write_text(contents.replace(old, new))


def prepare(args, root, lib_sha):
    library = checked(args.libcutils, lib_sha)
    select(checked(args.base, BASE), root, "source/",
           ("project/scripts/android-sdk-root.sh", "project/scripts/platform-libs.sh",
            "project/scripts/build-gralloc.sh", "project/scripts/build-graphics-probe.sh",
            "reproduction/linear_metadata_test.cpp", "upstream/mesa-25.2.8.tar.xz"),
           ("project/native/xenoid-gralloc/", "project/native/xenoid-graphics-probe/"))
    # Project the DS overlay onto the exact source subset used by patch 0010.
    mesa = root / "mesa"
    select(checked(root / "upstream/mesa-25.2.8.tar.xz", MESA), mesa,
           "mesa-25.2.8/", MESA_FILES, STUBS)
    overlay = root / "overlay"
    select(checked(args.ds, DS), overlay, "overlay/", MESA_FILES, STUBS)
    for path in overlay.rglob("*"):
        if path.is_file():
            dest = mesa / path.relative_to(overlay)
            dest.parent.mkdir(parents=True, exist_ok=True)
            path.replace(dest)
    for name, digest in YUV.items():
        (root / name).write_bytes(checked(ROOT / "addons/rootfs-graphics/mesa-yuv" / name, digest))
    project = root / "project"
    checked(project / "native/xenoid-gralloc/xenoid_linear_gralloc.h", HEADER)
    checked(mesa / MESA_FILES[-1], HEADER)
    # Keep upstream cache verification. Abort on a cold cache before any Docker lookup.
    cache = project / ".xenoid/cache/platform-libs" / lib_sha
    cache.mkdir(parents=True)
    (cache / "libcutils.so").write_bytes(library)
    scripts = project / "scripts"
    platform = scripts / "platform-libs.sh"
    replace(platform, "7bab7accfb8bf5ff81b245c00b8e4a5efae3127d1ba1edbdfb8eb38a189b884d", lib_sha)
    replace(platform, 'missing+=("$name")', 'fail "offline_cache_miss:$name"')
    platform.chmod(0o700)
    replace(scripts / "build-graphics-probe.sh", "aarch64-linux-android33-clang",
            "x86_64-linux-android33-clang", 2)
    probes = project / "native/xenoid-graphics-probe"
    replace(probes / "graphics_probe.c", "!defined(__aarch64__)", "!defined(__x86_64__)")
    replace(probes / "graphics_probe.c", "Android ARM64", "Android x86_64")
    replace(probes / "vulkan_probe.cpp", "Android-arm64-isolated-lab", "Android-x86_64-isolated-lab")
    # Keep the host oracle's temporary fd in this build's private working directory.
    replace(root / "reproduction/linear_metadata_test.cpp", "/tmp/xenoid-metadata-", "./xenoid-metadata-")


def host_checks(root, env):
    patch = root / "0010-android-yuv-import.patch"
    subprocess.run(["patch", "-p1", "-F", "0"], cwd=root / "mesa", env=env,
                   input=patch.read_bytes(), check=True, stdout=subprocess.PIPE)
    checks = subprocess.check_output([sys.executable, "-IB", "check_import.py", "mesa"],
                                     cwd=root, env=env, text=True).strip()
    if checks != "Passed 113 checks for YUV offsets and llvmpipe import bounds":
        raise ValueError("Missing import checks")
    gralloc = root / "project/native/xenoid-gralloc"
    subprocess.run(["c++", "-std=c++17", "-DXENOID_MESA_LINEAR_GRALLOC_V1", "-I", gralloc,
                    "reproduction/linear_metadata_test.cpp", gralloc / "linear_metadata.cpp",
                    "-o", "metadata-test"], check=True, cwd=root, env=env)
    test = json.loads(subprocess.check_output(["./metadata-test"], cwd=root, env=env))
    if test != {"passed": True, "cases": 29, "wire_bytes": 48, "metadata_bytes": 40}:
        raise ValueError("Unexpected linear allocator test result")
    return {"metadata": test, "import": checks}


def inspect_probe(tools, path, env):
    info = subprocess.check_output([tools / "llvm-readelf", "-hldW", path], env=env, text=True)
    if (not all(re.search(pattern, info, re.MULTILINE) for pattern in (
            r"^\s*Class:\s+ELF64$", r"^\s*Machine:\s+Advanced Micro Devices X86-64$",
            r"^\s*Type:\s+DYN\b", r"Requesting program interpreter: /system/bin/linker64\]",
            r"\(NEEDED\).*\[libc\.so\]")) or
            any(word in info for word in ("(TEXTREL)", "(RPATH)", "(RUNPATH)", "libc++_shared.so"))):
        raise ValueError(f"Invalid Android x86_64 executable {path.name}")
    return {"machine": "X86-64", "class": "ELF64", "bytes": path.stat().st_size,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def build(args, root):
    graphics = runpy.run_path(str(ROOT / "multiarch/native-graphics/build.py"))
    tools = graphics["toolchain"](args.ndk)
    ndk = args.ndk.resolve()
    env = {**os.environ, "ANDROID_NDK_HOME": str(ndk), "TMPDIR": str(root),
           "LC_ALL": "C", "PYTHONDONTWRITEBYTECODE": "1"}
    prepare(args, root, graphics["LIBCUTILS"])
    checks = host_checks(root, env)
    project = root / "project"
    output = root / "out"
    output.mkdir()
    for recipe in (["scripts/build-gralloc.sh", "x86_64", "mesa"], ["scripts/build-graphics-probe.sh"]):
        subprocess.run(["bash", *recipe], cwd=project, check=True, env=env, stdout=subprocess.PIPE)
    hal = "gralloc.redroid.so"
    (project / "native/xenoid-mesa-gralloc" / hal).rename(output / hal)
    artifacts = {hal: graphics["inspect_elf"](tools, output / hal, hal,
                  {"HMI", "gralloc_get_linear_buffer_info_v1"}, {"liblog.so", "libcutils.so"})}
    for name in PROBES:
        (project / "native/xenoid-graphics-probe" / name).rename(output / name)
    for name, flags in (("layout", ["-Imesa/include/android_stub", "-landroid"]), ("vk-smoke", [])):
        subprocess.run([tools / "x86_64-linux-android33-clang", "-std=c11", "-O2", "-Wall",
                        "-Werror", name + ".c", *flags, "-ldl", "-o", output / name],
                       cwd=root, env=env, check=True)
    for name in (*PROBES, "layout", "vk-smoke"):
        artifacts[name] = inspect_probe(tools, output / name, env)
    report = {"drivers_built": False, "runtime_tested": False, "host_checks": checks,
              "base_sha256": BASE, "ds_sha256": DS, "mesa_sha256": MESA,
              "contract_sha256": HEADER, "libcutils_sha256": graphics["LIBCUTILS"],
              "ndk": graphics["NDK"], "local_inputs": YUV, "artifacts": artifacts}
    (output / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    args.out.mkdir(mode=0o700)
    for path in output.iterdir():
        path.rename(args.out / path.name)
    print(json.dumps(report, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("ndk", "base", "ds", "libcutils", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    args.out = args.out.absolute()
    if (args.out.exists() or args.out.is_symlink() or not args.out.parent.is_dir()
            or args.out.resolve().is_relative_to(ROOT)):
        parser.error("Choose a new directory outside the checkout with an existing parent")
    with tempfile.TemporaryDirectory(dir=args.out.parent) as directory:
        build(args, Path(directory))


if __name__ == "__main__":
    main()
