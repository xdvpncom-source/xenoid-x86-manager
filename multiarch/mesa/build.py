#!/usr/bin/env python3
"""Build Xenoid's DS + YUV Mesa sources for Android x86_64 in a new private workspace.

No device, system install, driver selection or release manifest is involved.
--plan checks inputs and cross-build recipes without compiling any drivers.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tarfile


ROOT = Path(__file__).resolve().parents[2]
PARTIAL = ROOT / "multiarch/port/mesa.py"
kit = runpy.run_path(str(PARTIAL))
graphics = runpy.run_path(str(ROOT / "multiarch/native-graphics/build.py"))
LLVM = "f09e304ca98bb809f492ec34f94f587361b4b0d06ed783fb3a41e7fb218e47a1"
YUV_C = "0d36c4ecac8c7ba5d117937057d0f5ca1da53d3443f6cc8d598b0dc934095253"
SOURCES = {
    "mesa-25.2.8.tar.xz": ("mesa", kit["MESA"]),
    "cmake-20.1.6.src.tar.xz": ("cmake", "b4b3efa5d5b01b3f211f1ba326bb6f0c318331f828202d332c95b7f30fca5f8c"),
    "glslang-16.6.0.tar.gz": ("glslang", "9c09b901149c729df745057dafa815278aaa101b84d2b6e14f16a42de52f97f2"),
    "libdrm-2.4.123.tar.xz": ("mesa/subprojects/libdrm-2.4.123",
                             "a2b98567a149a74b0f50e91e825f9c0315d86e7be9b74394dae8b298caadb79e"),
}
SCRIPTS = ("build_llvm_android.sh", "build_glslang.sh", "configure_mesa_android.sh")
DRIVERS = ("src/gallium/targets/lavapipe/vulkan.lvp.so",
           "src/gallium/targets/dri/libgallium_dri.so", "src/egl/libEGL_mesa.so",
           "src/mapi/es1api/libGLESv1_CM_mesa.so", "src/mapi/es2api/libGLESv2_mesa.so",
           "subprojects/libdrm-2.4.123/libdrm.so")
REMOVED = "src/gallium/frontends/lavapipe/lvp_pipeline_cache.c"
GIB = 1024 ** 3


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def recipes(args):
    """Reuse the pinned V2 toolchain scripts with DS's exact driver options."""
    root = args.out
    scripts = root / "project/native/mesa-build"
    kit["select"](kit["checked"](args.base, kit["BASE"]), root, "source/",
                  tuple("project/native/mesa-build/" + item for item in SCRIPTS), ("upstream/",))
    for name, (_, expected) in SOURCES.items():
        if digest(root / "upstream" / name) != expected:
            raise ValueError(f"Invalid source archive {name}")
    ds = root / "ds"
    kit["select"](kit["checked"](args.ds, kit["DS"]), ds, "", (), ("",))
    inventory = {p.relative_to(ds).as_posix(): digest(p) for p in ds.rglob("*")
                 if p.is_file() and p.name != "SHA256SUMS"}
    wanted = {line[66:]: line[:64] for line in (ds / "SHA256SUMS").read_text().splitlines()}
    if inventory != wanted or (ds / "REMOVED.txt").read_text().strip() != REMOVED:
        raise ValueError("DS source inventory changed")
    for name, expected in {**kit["YUV"], "yuv.c": YUV_C}.items():
        (root / name).write_bytes(kit["checked"](ROOT / "addons/rootfs-graphics/mesa-yuv" / name, expected))
    replace = kit["replace"]
    llvm = scripts / SCRIPTS[0]
    replace(llvm, "ANDROID_ABI=arm64-v8a", "ANDROID_ABI=x86_64")
    replace(llvm, "aarch64-linux-android33", "x86_64-linux-android33", 2)
    replace(llvm, "LLVM_TARGETS_TO_BUILD=AArch64", "LLVM_TARGETS_TO_BUILD=X86")
    replace(scripts / SCRIPTS[1], "--parallel 2", '--parallel "$TASK_JOBS"')
    mesa = scripts / SCRIPTS[2]
    replace(mesa, "aarch64", "x86_64", 6)
    replace(mesa, 'next((Path(os.environ[\'TASK_NDK\']) / \'toolchains/llvm/prebuilt\').iterdir()) / \'bin\'',
            "Path(os.environ['NDK_BIN'])")
    replace(mesa, '--cross-file "$TASK_ROOT/android-x86_64.ini"',
            '--cross-file "$TASK_ROOT/android-x86_64.ini" --wrap-mode=nodownload')
    # Both original projects specify the same Mesa feature set. Refuse drift.
    def options(script):
        return [s for s in script.read_text().split() if s.startswith(("-D", "--force-", "--allow-"))]
    if options(mesa) != options(ds / "build-android.sh"):
        raise ValueError("V2 and DS Mesa options disagree")
    for name in SCRIPTS:
        subprocess.run(["bash", "-n", scripts / name], check=True)
    return scripts


def unpack(archive, expected, target):
    """Use only the verified input stream, inside the new private workspace."""
    target.mkdir(parents=True)
    with archive.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != expected:
            raise ValueError(f"Invalid digest for {archive.name}")
        src.seek(0)
        with tarfile.open(fileobj=src, mode="r|*") as package:
            prefix = None
            for entry in package:
                parts = Path(entry.name).parts
                if not parts or ".." in parts or parts[0] == "/" or entry.islnk():
                    raise ValueError("Unsafe source archive path")
                prefix = prefix or parts[0]
                if prefix != parts[0]:
                    raise ValueError("Expected one top-level source folder")
                if len(parts) == 1 or (target.name == "llvm" and parts[1] in
                                       {"test", "unittests", "docs", "examples", "benchmarks"}):
                    continue
                entry.name = str(Path(*parts[1:]))
                package.extract(entry, target, filter="data")


def sources(args, env):
    src = args.out / "sources"
    unpack(args.llvm, LLVM, src / "llvm")
    for name, (directory, sha) in SOURCES.items():
        unpack(args.out / "upstream" / name, sha, src / directory)
    mesa = src / "mesa"
    overlay = args.out / "ds/overlay"
    for path in overlay.rglob("*"):
        if path.is_file():
            dest = mesa / path.relative_to(overlay)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.parent.resolve().is_relative_to(mesa):
                raise ValueError("Invalid DS destination")
            # Some pristine source entries are relative symlinks. Replace each
            # entry itself with its DS file without writing through any link.
            dest.unlink(missing_ok=True)
            shutil.copyfile(path, dest)
    (mesa / REMOVED).unlink()
    kit["checked"](mesa / kit["MESA_FILES"][-1], kit["HEADER"])
    patch = args.out / "0010-android-yuv-import.patch"
    subprocess.run(["patch", "-p1", "-F", "0"], cwd=mesa, input=patch.read_bytes(), env=env, check=True)
    subprocess.run([sys.executable, "-IB", "check_import.py", mesa], cwd=args.out, env=env, check=True)


def build(args, scripts, env):
    root, jobs = args.out, str(args.jobs)
    def run(*cmd):
        if shutil.disk_usage(root).free < 2 * GIB:
            raise OSError("Below the upstream 2 GiB free disk reserve")
        print("+", *cmd, flush=True)
        subprocess.run(cmd, check=True, env=env, cwd=root)
    # Bootstrap host tblgen from the very same source as the Android library.
    host = root / "build-llvm-host"
    run("cmake", "-S", root / "sources/llvm", "-B", host, "-G", "Ninja",
        "-DCMAKE_BUILD_TYPE=Release", "-DLLVM_TARGETS_TO_BUILD=X86", "-DLLVM_INCLUDE_TESTS=OFF",
        "-DLLVM_INCLUDE_EXAMPLES=OFF", "-DLLVM_INCLUDE_BENCHMARKS=OFF", "-DLLVM_INCLUDE_DOCS=OFF",
        "-DLLVM_ENABLE_ZSTD=OFF", "-DLLVM_ENABLE_LIBXML2=OFF", "-DLLVM_ENABLE_ZLIB=OFF")
    run("cmake", "--build", host, "--target", "llvm-tblgen", "--parallel", jobs)
    env["LLVM_TABLEGEN"] = str(host / "bin/llvm-tblgen")
    for name in SCRIPTS:
        run("bash", scripts / name)
    run("ninja", "-C", root / "build-mesa-android", "-j", jobs, *DRIVERS)


def inspect_library(tools, path, libraries, env):
    # These drivers link against the newly staged NDK libc++_shared.so.
    # Keep the separate native HAL recipe's static libc++ requirement intact.
    info = subprocess.check_output([tools / "llvm-readelf", "-hdW", "--dyn-syms", path],
                                   text=True, env=env)
    needed = set(re.findall(r"\(NEEDED\).*?\[([^]]+)\]", info))
    platform = {"libc.so", "libm.so", "libdl.so", "liblog.so", "libhardware.so",
                "libcutils.so", "libnativewindow.so", "libsync.so", "libandroid.so",
                "libz.so", "libvulkan.so", "libutils.so", "libbinder_ndk.so"}
    unknown = needed - libraries - platform
    defined = set(re.findall(r"\b(?:GLOBAL|WEAK)\s+(?:DEFAULT|PROTECTED)\s+\d+\s+([^@\s]+)", info))
    exports = {"vulkan.lvp.so": {"HMI", "vk_icdGetInstanceProcAddr"},
               "libLLVM.so": {"LLVMInitializeX86Target", "LLVMInitializeX86TargetInfo"},
               "libEGL_mesa.so": {"eglInitialize"}}.get(path.name, set())
    if (unknown or not exports <= defined or not needed or
            re.findall(r"\(SONAME\).*?\[([^]]+)\]", info) != [path.name] or
            not all(re.search(pattern, info, re.MULTILINE) for pattern in (
                r"^\s*Class:\s+ELF64$", r"^\s*Machine:\s+Advanced Micro Devices X86-64$",
                r"^\s*Type:\s+DYN\b")) or
            any(tag in info for tag in ("(TEXTREL)", "(RPATH)", "(RUNPATH)"))):
        raise ValueError(f"{path.name} ELF check failed, unknown dependencies {unknown}, "
                         f"missing exports {exports - defined}")
    return {"machine": "X86-64", "soname": path.name, "sha256": digest(path),
            "needed": sorted(needed), "required_exports": sorted(exports), "bytes": path.stat().st_size}


def inspect(root, tools, env):
    lib = root / "libraries"
    lib.mkdir()
    built = root / "build-mesa-android"
    paths = [built / p for p in DRIVERS] + [root / "build-llvm-android/lib/libLLVM.so",
            tools.parent / "sysroot/usr/lib/x86_64-linux-android/libc++_shared.so"]
    artifacts = {}
    for src in paths:
        dst = lib / src.name
        if src.name == "libEGL_mesa.so":
            subprocess.run([tools / "llvm-strip", "--strip-unneeded", src, "-o", dst], check=True, env=env)
        else:
            shutil.copyfile(src, dst)
        artifacts[src.name] = inspect_library(tools, dst, {p.name for p in paths}, env)
    for name in ("libEGL_mesa.so", "vulkan.lvp.so"):
        if b"\0gralloc_get_linear_buffer_info_v1\0" not in (lib / name).read_bytes():
            raise ValueError(f"{name} lacks the linear gralloc consumer")
    for name, define in (("yuv", []), ("yuv-installed", ["-DXENOID_QA_INSTALLED"])):
        probe = root / "probes" / name
        subprocess.run([tools / "x86_64-linux-android33-clang", "-std=c11", "-O2", "-Wall",
                        "-Werror", *define, root / "yuv.c", "-L", lib, "-lEGL_mesa",
                        "-lGLESv2_mesa", "-ldl", "-landroid", "-o", probe], env=env, check=True)
        artifacts[name] = kit["inspect_probe"](tools, probe, env)
    return artifacts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("ndk", "base", "ds", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("llvm", "libcutils"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--plan", action="store_true", help="only stage and check source recipes")
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    args.out = args.out.resolve()
    root = args.out
    if args.jobs < 1 or root.is_relative_to(ROOT) or root.exists() or not root.parent.is_dir():
        parser.error("Use positive --jobs and a new workspace outside the checkout")
    tools = graphics["toolchain"](args.ndk)
    if not args.plan:
        if not (args.libcutils and args.llvm):
            parser.error("Provide --libcutils and --llvm for compilation")
        if not hasattr(tarfile, "data_filter") or sys.version_info < (3, 12):
            parser.error("Use Python 3.12+ with tarfile data filtering")
        if shutil.disk_usage(root.parent).free < 2 * GIB:
            parser.error("Preserve the upstream 2 GiB free disk reserve")
        for cmd in ("cmake", "ninja", "meson", "patch", "pkg-config", "bison", "flex", "cc", "c++"):
            if not shutil.which(cmd):
                parser.error(f"Missing host dependency {cmd}")
    root.mkdir(mode=0o700)
    scripts = recipes(args)
    report = {"drivers_built": False, "runtime_tested": False, "application_qualified": False,
              "base_sha256": kit["BASE"], "ds_sha256": kit["DS"], "ndk": graphics["NDK"],
              "target": "x86_64-linux-android33", "jobs": args.jobs}
    if not args.plan:
        env = {**os.environ, "XENOID_MESA_BUILD_ROOT": str(root), "TASK_JOBS": str(args.jobs),
               "ANDROID_NDK_ROOT": str(args.ndk.resolve()), "NDK_BIN": str(tools),
               "TMPDIR": str(root), "PYTHONDONTWRITEBYTECODE": "1", "LC_ALL": "C",
               "TASK_PYTHON": sys.executable, "PATH": str(root / "host-tools/bin") + os.pathsep + os.environ["PATH"]}
        subprocess.run([sys.executable, "-IB", PARTIAL, "--ndk", args.ndk, "--base", args.base,
                        "--ds", args.ds, "--libcutils", args.libcutils, "--out", root / "probes"],
                       env=env, check=True)
        sources(args, env)
        build(args, scripts, env)
        report.update(artifacts=inspect(root, tools, env), llvm_sha256=LLVM, drivers_built=True)
    (root / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
