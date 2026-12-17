#!/usr/bin/env python3
"""Verify the original Xenoid artifact records, objects and output ABIs.

This is an inventory of build outputs. Live validation is a separate task
performed by xenoid doctor --require-runtime after successful convergence.
Only pass a trusted, locally staged checkout. This imports its Python code.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installation", type=Path, nargs="?", default=Path("/opt/xenoid-fleet"))
    root = parser.parse_args().installation.resolve(strict=True)
    metadata = json.loads((root / "port.json").read_bytes())
    if (metadata.get("schema") != "dev.xenoid.amd64-source/v1"
            or metadata.get("platform") != "linux/amd64"):
        parser.error("Expected a staged Xenoid x86_64 tree")
    src = root / "upstream"
    name = "upstream/src/xenoid/artifacts.py"
    expected = metadata["changes"][name]["after"]["sha256"]
    if hashlib.sha256((root / name).read_bytes()).hexdigest() != expected:
        parser.error("Xenoid artifact definitions differ from the port receipt")
    sys.path.insert(0, str(src / "src"))
    from xenoid.artifacts import ALL_TARGETS, ArtifactBuilder, ArtifactError
    builder = ArtifactBuilder(src)
    verified = []
    errors = {}
    for target in ALL_TARGETS:
        try:
            builder.snapshot([target])
        except ArtifactError as exc:
            errors[target] = exc.code
        else:
            verified.append(target)
    if not errors:
        builder.snapshot("release")
    print(json.dumps({"schema": "dev.xenoid.amd64-build-inventory/v1",
                      "revision": metadata["revision"], "platform": metadata["platform"],
                      "targets": len(ALL_TARGETS), "verified": verified,
                      "unavailable": errors, "allRecordsVerified": not errors,
                      "runtimeTested": False}, indent=2))
    return int(bool(errors))


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.exit(main())
