#!/usr/bin/env python3
"""Check an x86_64 Android Bluetooth ELF pair offline. Never execute either file."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import runpy
import struct
import subprocess
import sys


DELETER = "_ZN9rootcanal12_GLOBAL__N_117DeleteLinkManagerEPK11LinkManager"
SOURCE_VERIFIER_SHA256 = "86441c6143ee0c1f2c587a0469b1c9c8cb3eebcc28296ad42ab5c3b8f64c2e67"
REQUIRED_LIBS = {"android.hardware.bluetooth@1.0.so", "android.hardware.bluetooth@1.1.so",
                 "libhidlbase.so", "libc.so"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def regular(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size,
            f"Missing, linked or empty file {path}")
    return path.resolve(strict=True)


def sha(path):
    digest = hashlib.sha256()
    with regular(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(tool, *args):
    result = subprocess.run([tool, *args], env=dict(os.environ, LC_ALL="C"),
                            capture_output=True, text=True, timeout=120)
    require(result.returncode == 0, f"{tool} failed: {result.stderr[:300]}")
    return result.stdout


def image(path):
    """Hash the loaded bytes, excluding only the ELF section table coordinates."""
    data = bytearray(path.read_bytes())
    require(len(data) >= 64 and data[:7] == b"\x7fELF\x02\x01\x01", "Expected ELF64 little endian")
    header = struct.unpack_from("<HHIQQQIHHHHHH", data, 16)
    require(header[:3] == (3, 62, 1), "Expected x86_64 ET_DYN")
    entry, phoff, ehsize, phsize, phnum = header[3], header[4], *header[7:10]
    require(ehsize == 64 and phsize == 56 and phoff >= ehsize and phnum
            and phoff + phsize * phnum <= len(data), "Invalid program headers")
    digest = hashlib.sha256(data).hexdigest()
    data[40:48] = bytes(8)
    data[58:64] = bytes(6)
    segments, interpreters = [], []
    for index in range(phnum):
        kind, flags, offset, addr, _, size, memsize, align = struct.unpack_from(
            "<IIQQQQQQ", data, phoff + index * phsize)
        require(offset + size <= len(data), "ELF segment exceeds file")
        if kind == 3:
            interpreters.append(data[offset:offset + size])
        elif kind == 1:
            require(size <= memsize and flags & 3 != 3, "Invalid or writable executable PT_LOAD")
            segments.append([flags, offset, addr, size, memsize, align,
                             hashlib.sha256(memoryview(data)[offset:offset + size]).hexdigest()])
    require(interpreters == [b"/system/bin/linker64\0"], "Expected Android /system/bin/linker64")
    require(any(flags & 1 and addr <= entry < addr + size
                for flags, _, addr, size, *_ in segments), "Entry point outside executable segment")
    return {"sha256": digest, "bytes": len(data), "entry": entry, "segments": segments}


def dynamic_checks(dynamic, symbols):
    require(re.search(r"\(FLAGS_1\).*\bPIE\b", dynamic), "Expected PIE")
    require(not re.search(r"\((?:SONAME|RUNPATH|RPATH|TEXTREL)\)", dynamic),
            "Unexpected SONAME, runtime search path or text relocation")
    needed = re.findall(r"\(NEEDED\).*?\[(.*?)\]", dynamic)
    require(REQUIRED_LIBS <= set(needed) and all("/" not in name for name in needed),
            "Missing Bluetooth HIDL dependencies or embedded library path")
    require(re.search(r"\bFUNC\s+GLOBAL\s+(?:DEFAULT|PROTECTED)\s+\d+\s+__cfi_check\s*$",
                      symbols, re.M), "Missing exported __cfi_check")
    require(re.search(r"\bFUNC\s+GLOBAL\s+DEFAULT\s+UND\s+__cfi_slowpath@LIBC_OMR1"
                      r"(?:\s+\(\d+\))?\s*$", symbols, re.M), "Missing versioned CFI slowpath")
    return needed


def inspect(path, readelf):
    info = image(path)
    notes = run(readelf, "-nW", path)
    ids = re.findall(r"Build ID:\s*([a-fA-F0-9]+)", notes)
    require(len(ids) == 1, "Expected a single GNU build ID")
    info["build_id"] = ids[0]
    info["needed"] = dynamic_checks(run(readelf, "-dW", path), run(readelf, "--dyn-syms", "-W", path))
    sections = run(readelf, "-SW", path)
    info["symtab"] = bool(re.search(r"\]\s+\.symtab\s+SYMTAB\b", sections))
    info["debug_info"] = bool(re.search(r"\]\s+\.debug_info\s+", sections))
    return info


def check_pair(service, full):
    for key in ("entry", "segments", "build_id", "needed"):
        require(service[key] == full[key], f"ELF pair differs in {key}")
    require(full["symtab"] and full["bytes"] > service["bytes"]
            and service["sha256"] != full["sha256"] and not service["debug_info"],
            "Expected distinct stripped and symbol-bearing outputs")


def deleter_symbols(table):
    functions = [(name, int(addr, 16)) for addr, name in
                 re.findall(r"^([0-9a-fA-F]+)\s+[tT]\s+(\S+)$", table, re.M)]
    wrappers = [(name, addr) for name, addr in functions if "DeleteLinkManager" in name]
    bodies = [(name, addr) for name, addr in wrappers if name.endswith(".cfi")] or wrappers
    require(len(bodies) == 1 and len(wrappers) <= 2, "Missing or ambiguous typed deleter")
    body, address = bodies[0]
    require(re.fullmatch(DELETER + r"(?:\.(?:llvm\.)?[0-9a-fA-F]+)?(?:\.cfi)?", body),
            "Unexpected LinkManager deleter signature")
    target = [addr for name, addr in functions if name == "link_manager_destroy"]
    require(len(target) == 1, "Expected exactly one defined link_manager_destroy")
    return body, address, target[0]


def check_branch(text, body, address, destroy):
    labels = re.findall(r"^\s*([0-9a-fA-F]+) <([^>]+)>:", text, re.M)
    require(len(labels) == 1 and int(labels[0][0], 16) == address and labels[0][1] == body,
            "Disassembly does not identify the typed deleter")
    branches = re.findall(r"\b(?:call|jmp)[ql]?\s+([^\n]+)", text)
    require(len(branches) == 1, "Unexpected extra or missing call/jump in typed deleter")
    direct = re.fullmatch(r"(?:0x)?([0-9a-fA-F]+)\s+<link_manager_destroy>", branches[0].strip())
    require(direct and int(direct[1], 16) == destroy,
            "Typed deleter must call or tail-jump directly to link_manager_destroy")


def build_helpers(bundle):
    spec = importlib.util.spec_from_file_location("bluetooth_build", Path(__file__).with_name("run.py"))
    bt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bt)
    return bt, (bundle or bt.DEFAULT_BUNDLE).resolve(strict=True)


def command_checks(directory, bundle, service, full):
    """Recreate the reviewed command checks without executing saved build commands."""
    bt, bundle = build_helpers(bundle)
    selection = json.loads(regular(directory / "selection.json").read_bytes())
    require(selection["outputs"] == [str(service), str(full)]
            and bt.VARIANT.fullmatch(selection["variant"])
            and service.parent.name == selection["variant"]
            and full == service.parent / "unstripped" / bt.SERVICE and service.name == bt.SERVICE,
            "Selection does not match these exact x86_64 service paths")
    commands = regular(directory / "commands.json")
    data = json.loads(commands.read_bytes())
    require(data["input_sha256"] == sha(directory / "commands.txt"), "Ninja evidence changed")
    result = json.loads(run(sys.executable, "-I", "-B", "-c", bt.command_policy(bundle), commands))
    require(result == json.loads(regular(directory / "command-checks.json").read_bytes()),
            "Command evidence does not reproduce the original checks")
    require(result["required_commands"]["service_link"]["output"] == str(full),
            "The link command names a different output")
    return {"commands_sha256": sha(commands), "input_sha256": data["input_sha256"],
            "variant": selection["variant"], "checks": result}


def source_requested(args):
    options = (args.source_root, args.source_manifest, args.manifest_sha256)
    if all(value is None for value in options):
        return False
    require(all(options) and args.commands_dir,
            "Source validation requires --commands-dir, --source-root, --source-manifest and --manifest-sha256")
    require(re.fullmatch(r"[a-f0-9]{64}", args.manifest_sha256), "Invalid manifest SHA-256")
    return True


def source_checks(args, commands):
    bt, bundle = build_helpers(args.bundle)
    plan = json.loads(bt.pinned(bundle, "build/source-plan.json"))
    for name in ("validate_hal.py", "patch-manifest.json", "rootcanal-cfi-ownership.patch"):
        bt.pinned(bundle, name)
    helper = bundle / "build/source_tree.py"
    require(regular(helper) == helper and sha(helper) == SOURCE_VERIFIER_SHA256,
            "Source verifier changed")
    manifest_path = regular(args.source_manifest)
    require(sha(manifest_path) == args.manifest_sha256, "Source manifest digest mismatch")
    manifest = json.loads(manifest_path.read_bytes())
    heads = [{key: row[key] for key in ("path", "commit", "url")} for row in plan["projects"]]
    require(len(heads) == 319 and manifest["source_heads"] == heads and
            manifest["source_plan_sha256"] == bt.PINS["build/source-plan.json"] and
            manifest["approved_patch_manifest_sha256"] == bt.PINS["patch-manifest.json"],
            "Expected the original 319-project source plan and approved patch manifest")
    del manifest  # Release the full inventory before the original verifier reloads it.
    original = runpy.run_path(str(bundle / "validate_hal.py"))
    ignorelists = commands["checks"]["ignorelist_paths"]
    result = original["validate_source"](args.source_root, manifest_path, args.manifest_sha256,
                                         helper, SOURCE_VERIFIER_SHA256, ignorelists)
    return {**result, "verified_ignorelist_paths": ignorelists,
            "verifier_sha256": SOURCE_VERIFIER_SHA256}


def validate(args):
    with_source = source_requested(args)
    service, full = regular(args.service), regular(args.unstripped)
    stripped, symbols = inspect(service, args.readelf), inspect(full, args.readelf)
    check_pair(stripped, symbols)
    body, address, destroy = deleter_symbols(run(args.nm, "--defined-only", full))
    flag = "--disassemble-symbols=" if "LLVM" in run(args.objdump, "--version") else "--disassemble="
    assembly = run(args.objdump, "--no-show-raw-insn", flag + body, full)
    check_branch(assembly, body, address, destroy)
    commands = None
    if args.commands_dir:
        commands = command_checks(args.commands_dir, args.bundle, service, full)
    source = source_checks(args, commands) if with_source else None
    require(sha(service) == stripped["sha256"] and sha(full) == symbols["sha256"],
            "ELF inputs changed during inspection")
    return {"schema": "xenoid.bluetooth-x86_64-build-check/v1", "elf_checks_passed": True,
            "validator_sha256": sha(Path(__file__)), "service": stripped, "unstripped": symbols,
            "interpreter": "/system/bin/linker64", "cfi_symbols_verified": True,
            "typed_deleter": body, "direct_target": "link_manager_destroy",
            "target_commands": commands, "source": source, "deployed": False, "runtime_health_verified": False,
            "limitations": ["Sanitizer ignorelist policy needs independent review" if source else
                            "No source attestation or sanitizer ignorelist review",
                            "No dependency resolution against a running Android image",
                            "No release qualification or Bluetooth HCI test"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--service", type=Path, required=True)
    parser.add_argument("--unstripped", type=Path, required=True)
    parser.add_argument("--commands-dir", type=Path, help="Recheck the runner's commands evidence directory")
    parser.add_argument("--bundle", type=Path, help="Original pinned Bluetooth bundle for command checks")
    parser.add_argument("--source-root", type=Path, help="Root of the original 319-project checkout")
    parser.add_argument("--source-manifest", type=Path, help="Attestation created by build/source_tree.py")
    parser.add_argument("--manifest-sha256", type=str.lower, help="Trusted digest of the source attestation")
    for tool in ("readelf", "nm", "objdump"):
        parser.add_argument("--" + tool, default=tool)
    try:
        print(json.dumps(validate(parser.parse_args()), indent=2, sort_keys=True))
    except (ValueError, KeyError, TypeError, IndexError, OSError, subprocess.SubprocessError) as error:
        print(json.dumps({"validation_failed": True, "error": str(error)}), file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
