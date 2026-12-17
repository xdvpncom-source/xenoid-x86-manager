#!/usr/bin/env python3
"""Build Xenoid's DS + YUV Mesa sources for Android x86_64 in a new private workspace.

No device, system install, driver selection or release manifest is involved.
--plan checks inputs and cross-build recipes without compiling any drivers.
--resume SHA256 is only for a failed build that printed a checkpoint digest.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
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
RECIPE_SHA256 = {
    "build_llvm_android.sh": "f10aef4e6fd6b5f867542d851a5f13b6ae1ba90a0275474dd7b22f270efe5417",
    "build_glslang.sh": "23feeca14609fd467a5161a9fbcfc5d1d152354abca2afaa17c16ab016298be1",
    "configure_mesa_android.sh": "07b67abfe52e3fdb50054a469820f73dcc558248aa339c34247466354442d80d",
}
DRIVERS = ("src/gallium/targets/lavapipe/vulkan.lvp.so",
           "src/gallium/targets/dri/libgallium_dri.so", "src/egl/libEGL_mesa.so",
           "src/mapi/es1api/libGLESv1_CM_mesa.so", "src/mapi/es2api/libGLESv2_mesa.so",
           "subprojects/libdrm-2.4.123/libdrm.so")
ICD = "src/gallium/targets/lavapipe/lvp_icd.x86_64.json"
REMOVED = "src/gallium/frontends/lavapipe/lvp_pipeline_cache.c"
GIB = 1024 ** 3
RECEIPT = ".xenoid-mesa-retry.json"
HOST_TOOLS = ("bash", "cmake", "ninja", "meson", "patch", "pkg-config", "bison", "flex", "cc", "c++", "python3")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@contextmanager
def locked_workspace(root):
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = os.fstat(fd)
        if (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700
                or not os.path.samestat(info, root.lstat()) or root.resolve() != root):
            raise ValueError("Expected a private, owned workspace without aliases")
        yield
    finally:
        os.close(fd)


def binding(args, tools):
    """Recheck the original pins and bind the local build tools to the retry."""
    for path, expected in ((args.base, kit["BASE"]), (args.ds, kit["DS"]),
                           (args.llvm, LLVM), (args.libcutils, graphics["LIBCUTILS"])):
        if not path.is_file() or path.is_symlink() or digest(path) != expected:
            raise ValueError(f"Unexpected build input {path.name}")
    for name, expected in {**kit["YUV"], "yuv.c": YUV_C}.items():
        kit["checked"](ROOT / "addons/rootfs-graphics/mesa-yuv" / name, expected)
    ndk = args.ndk.resolve()
    files = [Path(__file__), PARTIAL, ROOT / "multiarch/native-graphics/build.py",
             Path(sys.executable), ndk / "source.properties", ndk / "build/cmake/android.toolchain.cmake",
             ndk / "shader-tools" / tools.parent.name / "glslc",
             tools.parent / "sysroot/usr/lib/x86_64-linux-android/libc++_shared.so"]
    files += [tools / name for name in ("clang", "ld.lld", "llvm-ar", "llvm-strip", "llvm-readelf",
                                        "x86_64-linux-android33-clang", "x86_64-linux-android33-clang++")]
    files += [Path(shutil.which(name)) for name in HOST_TOOLS]
    deps = [(str(p.absolute()), str(p.resolve()), digest(p)) for p in files]
    packages = [(name, importlib.metadata.version(name)) for name in ("Mako", "packaging", "PyYAML", "meson")]
    variables = ("PATH", "CC", "CXX", "CFLAGS", "CXXFLAGS", "LDFLAGS", "CMAKE", "MESON", "NINJA")
    state = (deps, packages, [os.environ.get(name) for name in variables], str(args.out),
             args.out.stat().st_dev, args.out.stat().st_ino, os.geteuid())
    return hashlib.sha256(json.dumps(state).encode()).hexdigest()


def inventory(root, *, inputs=False):
    """Hash regular files without following output links or traversing source links."""
    result = hashlib.sha256()
    immutable = {"project", "upstream", "ds", "sources", "probes", *kit["YUV"], "yuv.c"}
    # Meson creates these two files inside the source tree. They remain part
    # of the full checkpoint, including the generated LLVM fallback program.
    generated = {"sources/mesa/subprojects/.wraplock", "sources/mesa/subprojects/llvm/meson.build"}

    def visit(path):
        relative = path.relative_to(root).as_posix()
        info = path.lstat()
        if info.st_uid != os.geteuid():
            raise ValueError(f"Foreign workspace entry {relative}")
        if stat.S_ISDIR(info.st_mode):
            value = "directory"
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            if inputs and relative in generated:
                return
            value = digest(path)
        elif (stat.S_ISLNK(info.st_mode) and relative.startswith("sources/")
              and relative not in generated and path.resolve().is_relative_to(root / "sources")):
            # The pinned archives contain relative in-tree source links.
            value = os.readlink(path)
        else:
            raise ValueError(f"Unsafe workspace entry {relative}")
        result.update(json.dumps([relative, info.st_mode, value,
                                  None if inputs else info.st_mtime_ns]).encode() + b"\n")
        if stat.S_ISDIR(info.st_mode):
            for child in sorted(path.iterdir()):
                visit(child)

    for child in sorted(root.iterdir()):
        if child.name != RECEIPT and (not inputs or child.name in immutable):
            visit(child)
    return result.hexdigest()


def checkpoint(root, key, initial):
    if inventory(root, inputs=True) != initial:
        raise ValueError("Prepared sources or recipes changed")
    receipt = {"binding": key, "inputs": initial, "tree": inventory(root)}
    data = json.dumps(receipt, sort_keys=True).encode()
    with (root / RECEIPT).open("xb") as target:
        target.write(data)
        target.flush()
        os.fsync(target.fileno())
    print("Retry this same build with --resume", hashlib.sha256(data).hexdigest(),
          file=sys.stderr, flush=True)


def consume(root, key, token):
    receipt = root / RECEIPT
    info = receipt.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_nlink != 1 or info.st_size > 1024):
        raise ValueError("Unsafe checkpoint file")
    original = json.loads(kit["checked"](receipt, token))
    if (original["binding"] != key or original["tree"] != inventory(root)
            or original["inputs"] != inventory(root, inputs=True)):
        raise ValueError("Build tools, sources or previous compilation state changed")
    if ((root / "report.json").exists() or (root / "libraries").exists()
            or not all((root / p).is_file() for p in ("probes/report.json", "sources/llvm/CMakeLists.txt",
                                                      "sources/mesa/meson.build", "sources/glslang/CMakeLists.txt"))):
        raise ValueError("Expected an incomplete compile with verified sources")
    for name, expected in RECIPE_SHA256.items():
        kit["checked"](root / "project/native/mesa-build" / name, expected)
    for name, expected in {**kit["YUV"], "yuv.c": YUV_C}.items():
        kit["checked"](root / name, expected)
    kit["checked"](root / "sources/mesa" / kit["MESA_FILES"][-1], kit["HEADER"])
    receipt.unlink()
    return original["inputs"]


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
        kit["checked"](scripts / name, RECIPE_SHA256[name])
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
    (mesa / "subprojects/llvm").mkdir(exist_ok=True)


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
    run("ninja", "-C", root / "build-mesa-android", "-j", jobs, *DRIVERS, ICD)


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


def install_drivers(root, env):
    # Meson puts build-tree RUNPATH entries for the Android stubs and
    # subprojects on intermediate DSOs. Only inspect the runtime install.
    built = root / "build-mesa-android"
    dest = root / "runtime-stage"
    dest.mkdir(mode=0o700)
    subprocess.run(["meson", "install", "-C", built, "--no-rebuild", "--tags", "runtime",
                    "--destdir", dest], cwd=root, env=env, check=True)
    prefix = dest / root.relative_to("/") / "install-mesa-android"
    files = [prefix / "lib" / Path(name).name for name in DRIVERS]
    icd = prefix / "share/vulkan/icd.d" / Path(ICD).name
    for path in [*files, icd]:
        if (path.resolve(strict=True) != path or not path.is_file() or
                path.stat().st_nlink != 1 or path.stat().st_size == 0):
            raise ValueError(f"Unexpected Mesa installation output {path.name}")
    if set((prefix / "lib").iterdir()) != set(files):
        raise ValueError("Unexpected Mesa runtime library inventory")
    return files


def inspect(root, tools, env):
    drivers = install_drivers(root, env)
    lib = root / "libraries"
    lib.mkdir()
    paths = drivers + [root / "build-llvm-android/lib/libLLVM.so",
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


def execute(args, tools):
    root = args.out
    scripts = root / "project/native/mesa-build" if args.resume else recipes(args)
    report = {"drivers_built": False, "runtime_tested": False, "application_qualified": False,
              "base_sha256": kit["BASE"], "ds_sha256": kit["DS"], "ndk": graphics["NDK"],
              "target": "x86_64-linux-android33", "jobs": args.jobs}
    if not args.plan:
        env = {**os.environ, "XENOID_MESA_BUILD_ROOT": str(root), "TASK_JOBS": str(args.jobs),
               "ANDROID_NDK_ROOT": str(args.ndk.resolve()), "NDK_BIN": str(tools),
               "TMPDIR": str(root), "PYTHONDONTWRITEBYTECODE": "1", "LC_ALL": "C",
               "TASK_PYTHON": sys.executable, "PATH": str(root / "host-tools/bin") + os.pathsep + os.environ["PATH"]}
        key = binding(args, tools)
        if args.resume:
            initial = consume(root, key, args.resume)
            subprocess.run([sys.executable, "-IB", "check_import.py", root / "sources/mesa"],
                           cwd=root, env=env, check=True)
        else:
            subprocess.run([sys.executable, "-IB", PARTIAL, "--ndk", args.ndk, "--base", args.base,
                            "--ds", args.ds, "--libcutils", args.libcutils, "--out", root / "probes"],
                           env=env, check=True)
            sources(args, env)
            initial = inventory(root, inputs=True)
        try:
            build(args, scripts, env)
        except (subprocess.CalledProcessError, KeyboardInterrupt, OSError):
            try:
                checkpoint(root, key, initial)
            except (OSError, ValueError) as error:
                print("No safe retry checkpoint.", error, file=sys.stderr)
            raise
        if inventory(root, inputs=True) != initial:
            raise ValueError("Build changed the original sources or recipes")
        report.update(artifacts=inspect(root, tools, env), llvm_sha256=LLVM, drivers_built=True)
    with (root / "report.json").open("x") as output:
        json.dump(report, output, indent=2, sort_keys=True)
        output.write("\n")
    print(json.dumps(report, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("ndk", "base", "ds", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("llvm", "libcutils"):
        parser.add_argument("--" + name, type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--plan", action="store_true", help="only stage and check source recipes")
    action.add_argument("--resume", metavar="SHA256", help="checkpoint digest from a failed build")
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    root = args.out.absolute()
    if args.resume is not None and not re.fullmatch("[0-9a-f]{64}", args.resume):
        parser.error("Supply the original checkpoint digest from the failed build log")
    if (args.jobs < 1 or root.resolve() != root or root.is_relative_to(ROOT)
            or not root.parent.is_dir() or root.exists() != bool(args.resume)):
        parser.error("Use a new private workspace outside the checkout or a checkpoint with --resume")
    args.out = root
    tools = graphics["toolchain"](args.ndk)
    if not args.plan:
        if not (args.libcutils and args.llvm):
            parser.error("Provide --libcutils and --llvm for compilation")
        if not hasattr(tarfile, "data_filter") or sys.version_info < (3, 12):
            parser.error("Use Python 3.12+ with tarfile data filtering")
        if shutil.disk_usage(root.parent).free < 2 * GIB:
            parser.error("Preserve the upstream 2 GiB free disk reserve")
        for cmd in HOST_TOOLS:
            if not shutil.which(cmd):
                parser.error(f"Missing host dependency {cmd}")
    if not args.resume:
        root.mkdir(mode=0o700)
    with locked_workspace(root):
        execute(args, tools)


if __name__ == "__main__":
    main()
