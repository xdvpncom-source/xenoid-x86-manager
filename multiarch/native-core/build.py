#!/usr/bin/env python3
"""Offline Android x86_64 builds of the Xenoid input and pre-init helpers."""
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


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
NDK = "27.2.12479018"
REVISION = "c07e56b4aef8cd7e4d56eed11c84781369d29997"
ARCHIVE = "f6e08f92d8bdd369ffa25e92a2e16591b9677fff986f3685b2e03e5b322e46de"
INPUT = "a4314442f39a59e2c9fd5eaac13b2aae0f09da330e5697ab4459c533d47892f2"
SOURCES = {
    "xenoid-pivot/xenoid_pivot.c":
        "974918e4951c673bbd8ce0c1cd67c52b8f028d4a7766fe272f6ce9ebdd84454b",
    "xenoid-profile-runtime/cold_seed.c":
        "2585b3012950e0ae718a191b9a254953d00d0d98485a8becdb85a2c196f48d5c",
    "xenoid-pivot/test_loop_direct_io.c":
        "1c8e31ced9da67d43816a4fd463b50550d33fe17c7a76b9fe7ee4f6da3ea1af9",
}
# The app input tool uses the normal Android linker. The pre-init tools must
# work before /system is present. The in-memory test alone needs API 30.
TARGETS = {
    "xenoid-input": ("xenoid_input.c", 21, False),
    "xenoid-pivot": ("xenoid_pivot.c", 29, True),
    "xenoid-cold-seed": ("cold_seed.c", 29, True),
    "test-loop-direct-io": ("test_loop_direct_io.c", 29, True),
    "test-input": ("test_input.c", 30, False),
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path, expected=None):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 12_000_000:
        raise ValueError(f"Expected a regular build input or output: {path.name}")
    data = path.read_bytes()
    if expected and digest(data) != expected:
        raise ValueError(f"SHA-256 mismatch: {path.name}")
    return data


def prepare(archive, scratch):
    # Read a single pinned C file. Never unpack or execute upstream scripts.
    with tarfile.open(fileobj=io.BytesIO(read(archive, ARCHIVE)), mode="r:gz") as tar:
        member = tar.getmember(f"xenoid-{REVISION}/native/xenoid-input/xenoid_input.c")
        if not member.isfile() or not 0 < member.size <= 1024**2:
            raise ValueError("Invalid input source")
        with tar.extractfile(member) as stream:
            data = stream.read()
        if digest(data) != INPUT:
            raise ValueError("Unexpected Xenoid input source")
        (scratch / "xenoid_input.c").write_bytes(data)
    for name, pin in SOURCES.items():
        src = ROOT / "nativebundle/source/native" / name
        (scratch / src.name).write_bytes(read(src, pin))
    (scratch / "test_input.c").write_bytes(read(HERE / "test_input.c"))


def toolchain(path):
    if not path:
        raise ValueError("Supply --ndk or set ANDROID_NDK_HOME")
    ndk = Path(path).resolve()
    if f"Pkg.Revision = {NDK}" not in (ndk / "source.properties").read_text().splitlines():
        raise ValueError(f"Use Android NDK {NDK}")
    host = {"Linux": "linux-x86_64", "Darwin": "darwin-x86_64"}.get(platform.system())
    if host is None:
        raise ValueError("Requires a Linux or macOS NDK host")
    return ndk / "toolchains/llvm/prebuilt" / host / "bin"


def build(tools, scratch, out):
    flags = ["-O2", "-s", "-Wall", "-Wextra", "-Werror",
             "-fstack-protector-strong", "-D_FORTIFY_SOURCE=2"]
    for name, (source, api, static) in TARGETS.items():
        compiler = tools / f"x86_64-linux-android{api}-clang"
        subprocess.run([compiler, *flags, *(["-static"] if static else []),
                        "-o", out / name, source], cwd=scratch, check=True,
                       env={**os.environ, "LC_ALL": "C", "TMPDIR": str(scratch)})
    (out / "check.sh").write_bytes(read(HERE / "check.sh"))


def inspect(tools, out):
    files = {}
    for name, (source, api, static) in TARGETS.items():
        binary = out / name
        data = read(binary)
        info = subprocess.check_output(
            [tools / "llvm-readelf", "--wide", "-h", "-l", "-d", "-x", ".note.android.ident", binary],
            env={**os.environ, "LC_ALL": "C"}, text=True)
        expected = "EXEC" if static else "DYN"
        for pattern in (r"^\s*Class:\s+ELF64$", rf"^\s*Type:\s+{expected}\b",
                        r"^\s*Machine:\s+Advanced Micro Devices X86-64$",
                        r"^\s*GNU_STACK\s+.*\sRW\s", r"^\s*GNU_RELRO\s",
                        rf"^0x[0-9a-f]+ 6f696400 {api:02x}000000 72323763 "):
            if not re.search(pattern, info, re.MULTILINE):
                raise ValueError(f"Unexpected Android ELF for {name}: {pattern}")
        loaders = re.findall(r"Requesting program interpreter: ([^\]]+)", info)
        libs = sorted(re.findall(r"\(NEEDED\).*?\[([^]]+)\]", info))
        if (loaders != ([] if static else ["/system/bin/linker64"]) or
                libs != ([] if static else ["libc.so", "libdl.so"])):
            raise ValueError(f"Unexpected Android runtime dependencies for {name}")
        files[name] = {"api": api, "static": static, "source": source, "needed": libs,
                       "bytes": len(data), "sha256": digest(data)}
    return {"target": "x86_64-linux-android", "ndk": NDK, "upstream_commit": REVISION,
            "archive_sha256": ARCHIVE, "files": files, "check_sha256": digest(read(out / "check.sh")),
            "scope": "cross-compile and ELF inspection"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--out", type=Path)
    group.add_argument("--inspect", type=Path)
    parser.add_argument("--archive", type=Path, help="pinned Umiade/xenoid codeload archive")
    parser.add_argument("--ndk", default=os.environ.get("ANDROID_NDK_HOME"))
    args = parser.parse_args()
    tools = toolchain(args.ndk)
    if args.inspect:
        report = inspect(tools, args.inspect)
        if report != json.loads(read(args.inspect / "report.json")):
            raise ValueError("Files differ from the build report")
    else:
        if args.archive is None:
            parser.error("--out requires --archive")
        out = args.out.absolute()
        if os.path.lexists(out) or ROOT in out.resolve().parents:
            raise ValueError("Use a new output directory outside this checkout")
        with tempfile.TemporaryDirectory(dir=out.parent, prefix=".core-") as directory:
            scratch = Path(directory).resolve()
            prepare(args.archive, scratch)
            stage = scratch / "result"
            stage.mkdir(mode=0o700)
            build(tools, scratch, stage)
            report = inspect(tools, stage)
            (stage / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
            stage.rename(out)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Native core check failed: {error}") from None
