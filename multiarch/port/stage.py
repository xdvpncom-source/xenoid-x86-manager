#!/usr/bin/env python3
"""Stage the pinned Xenoid source, reviewed source128 and Linux amd64 changes."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import platform
import subprocess
import sys
import tarfile
import tempfile
import types

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
REVISION = "c07e56b4aef8cd7e4d56eed11c84781369d29997"
GIT_TREE = "76cd44948d63fb5e35e70f5da2fdf59cd73809f1"
GIT_COMMIT = "0bfa844c7057108099b621afc8970b6c3fee46f6d29275fdcbe998ce8064eb47"
ARCHIVE = "f6e08f92d8bdd369ffa25e92a2e16591b9677fff986f3685b2e03e5b322e46de"
TRANSITION = "1bed044a09f9f050230a5cb6e58112e5e5c7f8d523f9c702f8b4e82a93806d66"
PARENT_NATIVE = "0b9d8483b7a473653ef08f3b0a2e736ddbe3bf93288f6c90f05800493f798965"
SOURCE128 = "6c9d44264a34988de42a048ddb921fb4fc6b5ee1ceab6e1abca7a4324c584ee6"
SDK = "166fbaa638c48bb14335bef8abd2790c03c5e5b88724ce43d5bb1f9baf605427"
SOURCE_ARCHIVE = "92f75a55395d213f5fcb179a59d2a122b5105653088d7ad9e8e593b832f99cbe"
MANAGER = {
    "xenoid-fleet": "aa60d00c5eb1a076da171bd84abb917afb2e8f7ae44db27b0c7d6b66f321142a",
    "install-toolchain.sh": "5b2c87c997d2e23ec19bdd950e8095a32e6a05f912be49d69fdcbad774aa5bf6",
    "defaults/bluejay-linux-arm.json": "fd30074046910e54d7d24acbdedb37e67043b425a7c94a7925d16e374ee96bb0",
}


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verified(path, digest):
    check(path.is_file() and not path.is_symlink(), f"expected regular file: {path}")
    data = path.read_bytes()
    check(sha(data) == digest, f"source digest mismatch: {path}")
    return data


def write(path, data, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(data)
    path.chmod(mode)


def relative(name):
    parts = PurePosixPath(name).parts
    check(parts and parts[0] != "/" and ".git" not in parts and ".." not in parts
          and name == "/".join(parts), f"invalid source path: {name}")
    return Path(*parts)


def git(tree, *args, data=None):
    env = {"PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.check_output(
        ["git", "-c", "core.autocrlf=false", "-c", "core.filemode=true", *args],
        cwd=tree, env=env, input=data,
    ).decode("ascii").strip()


def unpack(archive, tree):
    raw = verified(archive, ARCHIVE)
    tree.mkdir()
    prefix = "xenoid-" + REVISION
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        for member in tar:
            if member.isdir() and member.name == prefix:
                continue
            check(member.name.startswith(prefix + "/"), "unexpected archive revision")
            path = tree / relative(member.name[len(prefix) + 1:])
            if member.isdir():
                path.mkdir(exist_ok=True, parents=True)
            else:
                check(member.isfile(), f"non-regular archive member: {member.name}")
                write(path, tar.extractfile(member).read(), 0o755 if member.mode & 0o111 else 0o644)
    # Reconstitute the original shallow checkout offline. The public commit
    # object comes from 'git cat-file commit <revision>' in Umiade/xenoid.
    git(tree, "init", "-q", "--template=")
    git(tree, "add", "--force", "--all")
    check(git(tree, "write-tree") == GIT_TREE, "upstream Git tree differs from the pinned commit")
    commit = verified(HERE / "upstream.commit", GIT_COMMIT)
    check(git(tree, "hash-object", "-t", "commit", "-w", "--stdin", data=commit) == REVISION,
          "upstream commit does not match the pinned revision")
    write(tree / ".git/shallow", (REVISION + "\n").encode())
    git(tree, "update-ref", "--no-deref", "HEAD", REVISION)
    check(git(tree, "rev-parse", "HEAD^{tree}") == GIT_TREE, "upstream commit tree mismatch")
    git(tree, "fsck", "--strict", "--no-reflogs", "--no-progress")


def install_manifest(tree, builder, entries, pin):
    manifest = entries[builder.NATIVE_KEY][0]
    check(sha(manifest) == pin, "native manifest mismatch")
    control = json.loads(manifest)
    check(control["upstream_revision"] == REVISION, "wrong upstream revision")
    rows = control["files"]
    check(len(rows) == len({row["path"] for row in rows}) == 128, "unexpected source closure")
    for row in rows:
        path = tree / relative(row["path"])
        data, mode = entries[builder.PREFIX + row["path"]]
        check(sha(data) == row["sha256"] and len(data) == row["bytes"]
              and mode == int(row["mode"], 8) and mode in (0o644, 0o755),
              f"invalid source128 entry: {path}")
        original = sha(path.read_bytes()) if path.exists() else None
        if original != row["sha256"]:
            check(original in row["before_sha256"], f"unexpected parent file: {path}")
            if original is not None:
                path.unlink()
            write(path, data, mode)
        check(path.stat().st_mode & 0o777 == mode and sha(path.read_bytes()) == row["sha256"],
              f"source128 verification failed: {path}")


def overlay(tree, receipts):
    source = PROJECT / "addons/rootfs-graphics/functional-successor/transition.py"
    module = types.ModuleType("reviewed_transition")
    module.__file__ = str(source)
    exec(compile(verified(source, TRANSITION), str(source), "exec"), module.__dict__)
    builder, candidate = module.reviewed()
    entries = candidate["entries"]
    check(sha(candidate["archive"]) == SOURCE_ARCHIVE, "reviewed archive mismatch")
    check(sha(entries[builder.SDK_KEY][0]) == SDK, "SDK manifest mismatch")
    # Five v4 entries accept only their exact source128 predecessor.
    install_manifest(tree, builder, builder.parent(), PARENT_NATIVE)
    install_manifest(tree, builder, entries, SOURCE128)
    for name in (builder.NATIVE_KEY, builder.SDK_KEY, "SOURCE-NOTICES.md"):
        write(receipts / relative(name), entries[name][0])


def inventory(root):
    result = {}
    for folder, dirs, files in os.walk(root):
        if ".git" in dirs:
            dirs.remove(".git")
        for filename in files:
            path = Path(folder) / filename
            check(path.is_file() and not path.is_symlink(), f"unexpected staged file: {path}")
            result[path.relative_to(root).as_posix()] = {
                "sha256": sha(path.read_bytes()), "mode": format(path.stat().st_mode & 0o777, "04o")
            }
    return result


def stage(archive, output):
    import cpu
    import guest_hal
    import guest_tools
    import toolchain

    output = output.absolute()
    check(not os.path.lexists(output), "output must be a new directory")
    check((PROJECT / "multiarch/image.txt").read_text().strip() == cpu.IMAGE, "unexpected image pin")
    with tempfile.TemporaryDirectory(prefix=".xenoid-stage-", dir=output.parent) as temp:
        root = Path(temp) / "installation"
        root.mkdir()
        tree = root / "upstream"
        unpack(archive, tree)
        overlay(tree, root / "source128")
        for name, pin in MANAGER.items():
            write(root / name, verified(PROJECT / name, pin), 0o644 if name.endswith(".json") else 0o755)
        before = inventory(root)
        cpu.apply(root)
        guest_tools.apply(tree)
        guest_hal.apply(tree)
        toolchain.apply(root)
        after = inventory(root)
        delta = {name: {"before": before.get(name), "after": after.get(name)}
                 for name in sorted(before.keys() | after.keys()) if before.get(name) != after.get(name)}
        receipt = {
            "schema": "dev.xenoid.amd64-source/v1", "platform": "linux/amd64",
            "image": cpu.IMAGE, "revision": REVISION, "gitTree": GIT_TREE,
            "upstreamArchiveSha256": ARCHIVE, "source128Sha256": SOURCE128,
            "sdkManifestSha256": SDK, "reviewedArchiveSha256": SOURCE_ARCHIVE,
            "runtimeQualification": None, "changes": delta,
        }
        write(root / "port.json", (json.dumps(receipt, sort_keys=True, indent=2) + "\n").encode())
        check(not os.path.lexists(output), "output already exists")
        root.rename(output)
    return {"staged": True, "path": str(output), "revision": REVISION, "changedFiles": len(delta),
            "platform": "linux/amd64", "runtimeQualification": None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--arch", choices=("amd64", "auto"), default="auto")
    args = parser.parse_args()
    if args.arch == "auto" and (platform.system() != "Linux"
                                or platform.machine().lower() not in {"amd64", "x86_64"}):
        parser.error("automatic staging requires Linux amd64. Use the original ARM64 installer on ARM64")
    try:
        print(json.dumps(stage(args.archive, args.output), sort_keys=True))
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"staging failed: {error}\n")


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    main()
