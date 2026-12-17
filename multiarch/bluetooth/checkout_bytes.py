#!/usr/bin/env python3
"""Reproduce the exact Git blobs for Windows-only files in the Bluetooth checkout.

Run this before generating a graph. The original source verifier hashes raw
bytes and rejects Git's automatic CRLF expansion. Only --apply writes files.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess


runner = runpy.run_path(str(Path(__file__).with_name("run.py")))
require = runner["require"]
PROJECTS = {"external/jsoncpp", "external/lz4", "external/zstd"}
SUFFIXES = {".json", ".bat", ".cmd", ".rc", ".sln", ".vcproj", ".vcxproj"}


def git(project, *args):
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
    return subprocess.check_output(["git", "-C", project, *args], env=env)


def replacement(current, original):
    if current == original:
        return None
    require(b"\r" not in original and b"\n" in original and b"\0" not in original
            and current == original.replace(b"\n", b"\r\n"),
            "File has edits beyond automatic CRLF conversion")
    return original


def prepare(root, bundle):
    require(root.is_absolute() and root.resolve(strict=True) == root, "Use a real absolute source path")
    plan = runner["pinned"](bundle, "build/source-plan.json").encode()
    owner = root / ".xenoid-bluetooth-build-owner.json"
    require(owner.resolve() == owner and json.loads(owner.read_bytes())["plan_sha256"]
            == hashlib.sha256(plan).hexdigest() and (root / "source-plan.json").read_bytes() == plan,
            "Unrecognized builder checkout")
    pending = {}
    for row in json.loads(plan)["projects"]:
        if row["path"] not in PROJECTS:
            continue
        project = root / row["path"]
        require(project.resolve() == project and (project / ".git").is_dir()
                and git(project, "rev-parse", "HEAD").decode().strip() == row["commit"],
                f"Unexpected project checkout {project.name}")
        for line in git(project, "ls-files", "--eol", "-z").decode().split("\0"):
            if not line:
                continue
            info, name = line.split("\t", 1)
            if info.split()[:2] != ["i/lf", "w/crlf"] or "eol=crlf" not in info.split():
                continue
            path = project / name
            require(path.resolve() == path and path.is_relative_to(project)
                    and path.is_file() and path.stat().st_nlink == 1 and path.suffix in SUFFIXES,
                    f"Unexpected path {name}")
            blob = git(project, "cat-file", "blob", f"{row['commit']}:{name}")
            original = replacement(path.read_bytes(), blob)
            if original is not None:
                pending[path] = original
    return pending


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=runner["DEFAULT_BUNDLE"])
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    pending = prepare(args.source, args.bundle.resolve(strict=True))
    for path, data in pending.items():
        if args.apply and replacement(path.read_bytes(), data) is not None:
            path.write_bytes(data)
            require(path.read_bytes() == data, "Failed to restore the original Git blob")
    print(json.dumps({"applied": args.apply, "files": [str(p.relative_to(args.source)) for p in pending]}))
