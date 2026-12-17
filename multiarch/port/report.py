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
import os
from pathlib import Path
import subprocess
import sys


DEFAULT = Path("/opt/xenoid-fleet")
REQUIRED = {"host", "preflight", "storage", "gates", "runtime"}


def summary(doc, name):
    """Keep the live readiness result without profile, host or device data."""
    if (doc.get("schema") != "dev.xenoid.doctor/v1"
            or doc.get("instance", {}).get("instanceName") != name
            or doc.get("runtimeRequired") is not True):
        raise ValueError(f"Unexpected doctor response for {name}")
    result = {"device": name}
    for key in ("ok", "complete", "runtimeAvailable", "runtimeRequired"):
        if type(doc.get(key)) is not bool:
            raise ValueError(f"Missing doctor status for {name}")
        result[key] = doc[key]
    checks = []
    seen = set()
    for item in doc["checks"]:
        field = item["name"]
        if (field not in REQUIRED or field in seen or type(item["ok"]) is not bool
                or type(item.get("skipped", False)) is not bool):
            raise ValueError(f"Unexpected doctor check for {name}")
        seen.add(field)
        row = {"name": field, "ok": item["ok"]}
        if item.get("skipped"):
            row["skipped"] = True
        if item.get("reason") == "gate-records-incomplete":
            row["reason"] = item["reason"]
        checks.append(row)
    if seen != REQUIRED:
        raise ValueError(f"Missing doctor checks for {name}")
    result["checks"] = checks
    ready = (result["ok"] and result["complete"] and result["runtimeAvailable"]
             and all(row["ok"] and not row.get("skipped") for row in checks))
    return result, ready


def doctor(root):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    for key in ("XENOID_EXPECT_INSTANCE_ID", "XENOID_INSTANCE", "XENOID_FLEET_UPSTREAM", "XENOID_PROJECT"):
        env.pop(key, None)

    def fleet(*args):
        return subprocess.run([root / "xenoid-fleet", *args], env=env, cwd=root,
                              stdout=subprocess.PIPE, timeout=600)

    listing = fleet("list", "--json")
    registry = json.loads(listing.stdout)
    if listing.returncode or registry.get("ok") is not True:
        raise ValueError("Fleet registry unavailable")
    checks = []
    ready = bool(registry["devices"])
    names = set()
    for device in registry["devices"]:
        number = device["id"]
        name = f"phone-{number}"
        if (type(number) is not int or number < 1 or device["instanceName"] != name
                or name in names or device.get("ok") is not True):
            raise ValueError("Invalid Fleet registry")
        names.add(name)
        proc = fleet("run", str(number), "--", "doctor", "--require-runtime")
        check, passed = summary(json.loads(proc.stdout), name)
        checks.append(check)
        ready = ready and passed and proc.returncode == 0
    return checks, ready


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installation", type=Path, nargs="?", default=DEFAULT)
    parser.add_argument("--with-doctor", action="store_true",
                        help="also check each installed device and report only readiness flags")
    args = parser.parse_args()
    root = args.installation.resolve(strict=True)
    if args.with_doctor and (root != DEFAULT or os.geteuid() != 0 or os.environ.get("HOME") != "/root"):
        parser.error("Use sudo -H on the installed host for --with-doctor")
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
    if len(ALL_TARGETS) != 26 or len(set(ALL_TARGETS)) != 26:
        parser.error("Unexpected v4 target list")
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
    report = {"schema": "dev.xenoid.amd64-build-inventory/v1",
              "revision": metadata["revision"], "platform": metadata["platform"],
              "targets": len(ALL_TARGETS), "verified": verified,
              "unavailable": errors, "allRecordsVerified": not errors, "runtimeTested": False}
    ok = not errors
    if args.with_doctor:
        checks, ready = doctor(root)
        ok = ok and ready
        report = {"build": report, "checks": checks, "ready": ok}
    print(json.dumps(report, indent=2))
    return int(not ok)


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.exit(main())
