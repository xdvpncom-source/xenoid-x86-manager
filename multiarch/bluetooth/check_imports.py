#!/usr/bin/env python3
"""Compare direct Android 13 amd64 vendor HAL imports in a pinned rootfs export.

Reads regular files only and never runs binaries from the image. No runtime
linker namespace or transitive dependency claims are made.
"""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import tarfile
import tempfile


HERE = Path(__file__).resolve().parent
ELF = runpy.run_path(str(HERE / "validate_elf.py"))
require, sha = ELF["require"], ELF["sha"]
PINS = "4f2e1a8c6da89b6a702dfb26454824f6957a7464415a9011612cbeb58fe217e9"
BASELINE = "vendor/bin/hw/android.hardware.bluetooth@1.1-service.sim"


def extract(stream, root):
    inventory = HERE / "base-deps.json"
    require(sha(inventory) == PINS, "Dependency manifest changed")
    pins = json.loads(inventory.read_bytes())
    paths = {}
    with tarfile.open(stream, mode="r|") as archive:
        for member in archive:
            if member.name not in pins:
                continue
            require(member.name not in paths and member.isfile() and 0 < member.size <= 32 * 1024**2,
                    f"Unexpected tar member {member.name}")
            data = archive.extractfile(member).read()
            require(hashlib.sha256(data).hexdigest() == pins[member.name],
                    f"Unexpected library hash for {member.name}")
            require(data[:7] == b"\x7fELF\x02\x01\x01" and data[18:20] == b"\x3e\x00",
                    "Expected amd64 library")
            # Use local numeric names, never extract tar paths or symlinks.
            paths[member.name] = root / str(len(paths))
            paths[member.name].write_bytes(data)
    require(set(paths) == set(pins), f"Missing dependencies {sorted(set(pins) - set(paths))}")
    return paths


def common_exports(libs, deps):
    require(set(libs) == set(deps), "Direct dependencies differ from the pinned vendor service")
    return set().union(*(set.intersection(*choices) for choices in libs.values()))


def check(args, root):
    bt, bundle = ELF["build_helpers"](args.bundle)
    bt.pinned(bundle, "validate_hal.py")
    upstream = runpy.run_path(str(bundle / "validate_hal.py"))
    paths = extract(args.rootfs, root)
    baseline = paths.pop(BASELINE)

    def dynamic(path):
        return upstream["dynamic"](ELF["run"](args.readelf, "-dW", path))

    def symbols(path):
        return upstream["symbols"](ELF["run"](args.readelf, "--dyn-syms", "-W", path))

    old = dynamic(baseline)
    libs = {}
    for location, path in paths.items():
        name = Path(location).name
        require(dynamic(path)["soname"] == [name], f"Wrong SONAME for {location}")
        libs.setdefault(name, []).append(symbols(path)[0])
    exports = common_exports(libs, old["needed"])
    candidate = ELF["regular"](args.service) if args.service else baseline
    before = sha(candidate)
    ELF["image"](candidate)
    if args.service:
        require(before != sha(baseline), "Candidate is the unmodified base service")
    require(dynamic(candidate) == old, "HAL dynamic contract changed")
    imports = symbols(candidate)[1]
    missing = imports - exports
    require(imports and not missing, f"Unresolved strong imports {sorted(missing)[:10]}")
    require(sha(candidate) == before, "HAL changed during inspection")
    return {"schema": "xenoid.bluetooth-x86_64-direct-imports/v1",
            "baseline_only": not args.service, "sha256": before, "dependency_pins": PINS,
            "direct_libraries": len(libs), "candidates": len(paths), "strong_imports": len(imports),
            "direct_imports_verified": True, "live_namespace_verified": False, "runtime_tested": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rootfs", type=Path, required=True, help="Local docker export tar")
    parser.add_argument("--service", type=Path, help="Test the original service if omitted")
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--readelf", default="readelf")
    with tempfile.TemporaryDirectory() as work:
        try:
            print(json.dumps(check(parser.parse_args(), Path(work)), indent=2))
        except (ValueError, KeyError, OSError, tarfile.TarError, subprocess.SubprocessError) as error:
            parser.exit(1, f"Bluetooth import check stopped: {error}\n")
