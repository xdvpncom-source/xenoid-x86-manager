#!/usr/bin/env python3
"""Build and inspect Android x86_64 graphics libraries in an isolated directory."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[2]
REVISION = "c07e56b4aef8cd7e4d56eed11c84781369d29997"
ARCHIVE = "f6e08f92d8bdd369ffa25e92a2e16591b9677fff986f3685b2e03e5b322e46de"
LIBCUTILS = "12592627400c94af6d4b9443d6c40aab8bca7871db1ee20a7201913b3afc34e0"
NDK = "27.2.12479018"
HEADER = "31bd0c430e462490ad396f518ef2f745ac254315fda347f2e6a8d6f6f9140827"
SOURCES = {
    "xenoid-profile-runtime/hwcomposer_wrapper.c":
        "a1f20b4c141cf1498e08afcf7671099271b7bb853562f0669b1e9b740dbeddab",
    "xenoid-frame-pacer/pacer.cpp":
        "aa8b8fc2002a95a71fc686299afa8fb08975b24b614db248aee061f7a0f6e76a",
}
QUEUE = ("_ZN7android19BufferQueueProducer11queueBufferEiRKNS_22IGraphicBufferProducer16"
         "QueueBufferInputEPNS1_17QueueBufferOutputE")
OUTPUTS = {
    "gralloc.redroid.so": ("gralloc.redroid.so", {"HMI"}, {"liblog.so", "libcutils.so"}),
    "hwcomposer.profile.so": ("hwcomposer.raven.so", {"HMI"}, {"libdl.so"}),
    "libgui_pacer.so": ("libgui_pacer.so", {QUEUE, "_ZN7android19BufferQueueProducerD1Ev",
                                            "_ZN7android19BufferQueueProducerD2Ev"},
                        {"libdl.so", "liblog.so"}),
}


def checked(path, expected):
    if not path.is_file() or path.stat().st_size > 12_000_000:
        raise ValueError(f"Missing or oversized input: {path.name}")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"SHA-256 mismatch: {path.name}")
    return data


def prepare(archive, lib, scratch):
    # Only ordinary files named by the recipe can enter the new private tree.
    gralloc = scratch / "xenoid-gralloc"
    gralloc.mkdir()
    prefix = f"xenoid-{REVISION}/native/xenoid-gralloc/"
    wanted = {prefix + name: gralloc / name for name in (
        "android_compat.h", "framebuffer.cpp", "gr.h", "gralloc.cpp", "gralloc_priv.h", "mapper.cpp")}
    with tarfile.open(fileobj=io.BytesIO(checked(archive, ARCHIVE)), mode="r:gz") as source:
        for member in source:
            if member.name not in wanted:
                continue
            if not member.isfile() or not 0 < member.size <= 1024**2:
                raise ValueError("Invalid gralloc source entry")
            with source.extractfile(member) as original, wanted.pop(member.name).open("xb") as target:
                target.write(original.read())
    if wanted:
        raise ValueError("Incomplete gralloc sources")
    checked(gralloc / "android_compat.h", HEADER)
    for name, digest in SOURCES.items():
        dest = scratch / name
        dest.parent.mkdir()
        dest.write_bytes(checked(ROOT / "nativebundle/source/native" / name, digest))
    (scratch / "libcutils.so").write_bytes(checked(lib, LIBCUTILS))


def toolchain(ndk):
    if not ndk:
        raise ValueError("Supply --ndk or set ANDROID_NDK_HOME")
    path = Path(ndk).resolve()
    if f"Pkg.Revision = {NDK}" not in (path / "source.properties").read_text().splitlines():
        raise ValueError(f"Use Android NDK {NDK}")
    host = {"Darwin": "darwin-x86_64", "Linux": "linux-x86_64"}.get(platform.system())
    if not host:
        raise ValueError("This recipe supports the Linux and macOS NDK hosts")
    return path / "toolchains/llvm/prebuilt" / host / "bin"


def inspect_elf(tools, path, soname, exports, required):
    text = subprocess.check_output(
        [tools / "llvm-readelf", "-h", "-d", "--dyn-syms", "--wide", path],
        env={**os.environ, "LC_ALL": "C"}, text=True)
    for pattern in (r"^\s*Class:\s+ELF64$", r"^\s*Type:\s+DYN\b",
                    r"^\s*Machine:\s+Advanced Micro Devices X86-64$"):
        if not re.search(pattern, text, re.MULTILINE):
            raise ValueError(f"Expected an ELF64 x86_64 shared object: {path.name}")
    if re.findall(r"\(SONAME\).*?\[([^]]+)\]", text) != [soname]:
        raise ValueError(f"Invalid SONAME: {path.name}")
    needed = set(re.findall(r"\(NEEDED\).*?\[([^]]+)\]", text))
    symbols = set(re.findall(r"\bGLOBAL\s+DEFAULT\s+\d+\s+(\S+)", text))
    if (not required <= needed or not exports <= symbols or "libc++_shared.so" in needed
            or "(TEXTREL)" in text or "(RPATH)" in text or "(RUNPATH)" in text):
        raise ValueError(f"Unexpected dependencies, relocations or exports: {path.name}")
    return {"machine": "X86-64", "class": "ELF64", "soname": soname,
            "needed": sorted(needed), "required_exports": sorted(exports),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size}


def inspect_outputs(tools, directory):
    return {name: inspect_elf(tools, directory / name, *spec) for name, spec in OUTPUTS.items()}


def build(tools, scratch, result):
    inspect_elf(tools, scratch / "libcutils.so", "libcutils.so", {"ashmem_create_region"}, {"libc.so"})
    cc = tools / "x86_64-linux-android29-clang"
    cxx = tools / "x86_64-linux-android29-clang++"
    hardening = ["-ffunction-sections", "-fdata-sections", "-fstack-protector-strong",
                 "-D_FORTIFY_SOURCE=2", "-Wl,--gc-sections"]
    strict = ["-Wall", "-Wextra", "-Werror"]
    jobs = {
        "gralloc.redroid.so": [cxx, "-std=gnu++17", *hardening, "-fno-exceptions", "-fno-rtti",
                               "-Ixenoid-gralloc", "xenoid-gralloc/gralloc.cpp",
                               "xenoid-gralloc/mapper.cpp", "xenoid-gralloc/framebuffer.cpp",
                               "-llog", "./libcutils.so", "-static-libstdc++"],
        "hwcomposer.profile.so": [cc, "-std=gnu11", *strict, *hardening,
                                  "xenoid-profile-runtime/hwcomposer_wrapper.c", "-ldl"],
        "libgui_pacer.so": [cxx, "-std=c++17", *strict, "-static-libstdc++",
                            "xenoid-frame-pacer/pacer.cpp", "-Wl,-Bsymbolic-functions",
                            "-Wl,-z,global", "-ldl", "-llog"],
    }
    env = {**os.environ, "TMPDIR": str(scratch), "LC_ALL": "C"}
    for name, args in jobs.items():
        dest = result / name
        subprocess.run([*args, "-O2", "-fPIC", "-fvisibility=hidden", "-shared",
                        "-Wl,-soname," + OUTPUTS[name][0], "-Wl,--exclude-libs,ALL",
                        "-Wl,-z,defs", "-Wl,-z,relro", "-Wl,-z,now", "-o", dest],
                       cwd=scratch, env=env, check=True)
        subprocess.run([tools / "llvm-strip", "--strip-unneeded", dest],
                       cwd=scratch, env=env, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ndk", default=os.environ.get("ANDROID_NDK_HOME"))
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--out", type=Path, help="new directory outside the checkout")
    action.add_argument("--inspect", type=Path, help="repeat checks of an existing output directory")
    parser.add_argument("--archive", type=Path, help="pinned Umiade/xenoid codeload archive")
    parser.add_argument("--libcutils", type=Path, help="pinned ReDroid amd64 /system/lib64/libcutils.so")
    args = parser.parse_args()
    tools = toolchain(args.ndk)
    if args.inspect:
        files = inspect_outputs(tools, args.inspect)
        report = json.loads((args.inspect / "report.json").read_text())
        if report["files"] != files:
            raise ValueError("Output files differ from the build report")
    else:
        if not args.archive or not args.libcutils:
            parser.error("--out requires --archive and --libcutils")
        out = args.out.absolute()
        if os.path.lexists(out) or ROOT in out.resolve().parents:
            raise ValueError("Use a new output directory outside this checkout")
        with tempfile.TemporaryDirectory(dir=out.parent, prefix=".graphics-") as tmp:
            scratch = Path(tmp)
            prepare(args.archive, args.libcutils, scratch)
            result = scratch / "result"
            result.mkdir(mode=0o700)
            build(tools, scratch, result)
            files = inspect_outputs(tools, result)
            report = {"scope": "build-and-elf-inspection", "runtime_tested": False,
                      "ndk": NDK, "target": "x86_64-linux-android29",
                      "upstream_commit": REVISION, "archive_sha256": ARCHIVE,
                      "libcutils_sha256": LIBCUTILS, "files": files}
            (result / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
            result.rename(out)
    print(json.dumps(files, indent=2, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Graphics check failed: {error}") from None
