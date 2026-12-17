#!/usr/bin/env python3
"""Generate and run the pinned Bluetooth build recipes for ReDroid x86_64.

Runs only on an owned source checkout. Only the pinned Android build tools
generate Ninja graphs. This runner leaves Android devices and the ARM64
qualification untouched and does not authorize deployment.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import tempfile


DEFAULT_BUNDLE = Path(__file__).resolve().parent.parent.parent / "nativebundle/bluetooth"
PINS = {
    "build/source-plan.json": "09e4e816c51ba836f52b423a2429a1fe151ddc76685a65a163b99022e825107f",
    "build/build_selected.sh": "502b8c2465109272fc5f50ca912fdf2529af98d936294c0e1ca12a3248e984ab",
    "build/build_host_prerequisites.sh": "39b4e6f749ef4c7129a575f1de040650052d5be9818ca5bfb88289efa46637de",
    "patch-manifest.json": "e407584167387231fb6fbb9654292a92fa9fabfec8b19e78eeb24793e597d1cf",
    "apply_source_patch.py": "90accc7aee6489115134b7ca941584bad4767d148512c2fb07ea29e6a03da56d",
    "rootcanal-cfi-ownership.patch": "7c2ed6b3fdcfbebcca47bd5b5d9c31e2c3506a9716c32cf8c5348295b5398cac",
    "capture_target_commands.py": "f65a36bd3ff0b94512f4c59071f5a8b74ca318b3e129705728dfb37f192fbc15",
    "validate_hal.py": "7c0a6567a3ae5010e79c893c723f6ea79d29c6c2aeb485ac76ea43f5e034f750",
}
PRODUCT = "redroid_x86_64_only"
SERVICE = "android.hardware.bluetooth@1.1-service.sim"
OUT = "out-bluetooth-r74-x86_64"
DIST = "dist-bluetooth-r74-x86_64"
MODULE = "soong/.intermediates/packages/modules/Bluetooth/system/test/rootcanal/" + SERVICE
VARIANT = re.compile(r"android_vendor\.33_x86_64(?:_[A-Za-z0-9.+-]+)*_cfi")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def pinned(bundle, name):
    path = bundle / name
    require(path.is_file() and path.resolve() == path, f"Missing or linked build input {name}")
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == PINS[name], f"Build input changed: {name}")
    return data.decode("utf-8")


def replace(source, old, new, count=1):
    require(source.count(old) == count, f"Unexpected recipe for {old}")
    return source.replace(old, new)


def recipe(bundle, root, evidence, *, host):
    name = "build/build_host_prerequisites.sh" if host else "build/build_selected.sh"
    text = pinned(bundle, name)
    text = replace(text, "redroid_arm64", PRODUCT, 2 if host else 1)
    text = replace(text, "out-bluetooth-r74", OUT, 2 if host else 1)
    text = replace(text, "dist-bluetooth-r74", DIST)
    lunch = f"lunch {PRODUCT}-userdebug"
    text = replace(text, lunch, lunch + '\n[[ "$(get_build_var TARGET_ARCH)" == x86_64 ]] || exit 68')
    if host:
        text = replace(text, "/work/source", str(root), 4)
        text = replace(text, "/work/artifacts", str(evidence), 3)
    else:
        text = replace(text, "ARM64", "x86_64")
        # The variant is obtained only from the actual Ninja output inventory.
        text = replace(text, "android_vendor.33_arm64_armv8-a_cfi",
                       '${XENOID_BT_VARIANT:?missing verified Ninja variant}')
    return text


def combine_recipe(bundle, root, evidence):
    """Run the pinned graph command with the existing Soong graph and no packaging."""
    graph = recipe(bundle, root, evidence, host=False)
    prefix, _, branch = graph.partition('if [[ "$PHASE" == graph ]]; then\n')
    command, sep, _ = branch.partition("\nelse\n")
    require(sep and command.count("build/soong/soong_ui.bash") == 1, "Unknown graph recipe")
    prefix = replace(prefix, "^(graph|build)$", "^combine$")
    prefix = replace(prefix, "graph|build ABSOLUTE_OWNED_SOURCE_ROOT",
                     "combine ABSOLUTE_OWNED_SOURCE_ROOT")
    command = replace(command, "--make-mode --skip-ninja -j1",
                      "--make-mode --skip-kati --skip-ninja --skip-soong-tests -j1")
    command = replace(command, "$DIST_DIR/graph.log", "$DIST_DIR/combine.log")
    return prefix + command[command.index("build/soong/soong_ui.bash"):] + "\n"


def check_source(root, bundle, env, patch):
    require(root.is_absolute() and root.resolve(strict=True) == root and root != Path("/"),
            "Use an absolute, non-symlink source checkout path")
    require(re.fullmatch(r"/[A-Za-z0-9_./-]+", str(root)), "Use a simple AOSP build path")
    for subdir in (OUT, DIST):
        require(not (root / subdir).is_symlink(), "Unexpected linked output directory")
    plan = pinned(bundle, "build/source-plan.json")
    owner = root / ".xenoid-bluetooth-build-owner.json"
    require(owner.is_file() and not owner.is_symlink() and
            json.loads(owner.read_bytes()).get("plan_sha256") == PINS["build/source-plan.json"],
            "Source ownership receipt missing or mismatched")
    checkout_plan = root / "source-plan.json"
    require(not checkout_plan.is_symlink() and checkout_plan.read_bytes() == plan.encode(),
            "Source plan mismatch")
    for row in json.loads(plan)["projects"]:
        project = root / row["path"]
        require(project.is_dir() and project.resolve() == project and (project / ".git").is_dir(),
                f"Missing project {row['path']}")
        head = subprocess.check_output(["git", "-C", project, "rev-parse", "HEAD"],
                                       env=env, text=True).strip()
        require(head == row["commit"], f"Wrong revision in {row['path']}")
    for name in ("apply_source_patch.py", "patch-manifest.json", "rootcanal-cfi-ownership.patch"):
        pinned(bundle, name)
    args = ["python3", "-I", "-B", bundle / "apply_source_patch.py", "--bluetooth-root",
            root / "packages/modules/Bluetooth"]
    if patch:
        args.append("--apply")
    status = json.loads(subprocess.check_output(args, env=env))
    require(status["ok"] and (status["already_applied"] or status["applied_now"])
            and status["cfi_disabled"] is False, "Run the patch phase first")
    return status


def check_file(path, *, allow_empty=False):
    require(path.is_file() and path.resolve() == path and (allow_empty or path.stat().st_size),
            f"Missing, linked or empty build file {path}")
    return path


def check_soong(root):
    out = root / OUT
    require(not os.path.lexists(out / "last_kati_suffix"), "Unexpected Kati packaging graph")
    check_file(out / "soong/.soong.kati_enabled", allow_empty=True)
    return check_file(out / "soong/build.ninja")


def check_graph(root):
    soong = check_soong(root)
    combined = check_file(root / OUT / "combined.ninja")
    directives = [line.strip() for line in combined.read_text().splitlines()
                  if re.match(r"(?:include|subninja|build|rule|default)\b", line.strip())]
    require(directives == ["subninja " + str(soong)],
            "Unexpected combined graph. Inspect the graph log before continuing.")


def sha256_file(path):
    # build.ninja is several GiB even in the partial source tree.
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def combine_preflight(root):
    graph = check_soong(root)
    require(not os.path.lexists(root / OUT / "combined.ninja"), "Combined graph already exists")
    android = check_file(graph.parent / f"Android-{PRODUCT}.mk")
    installs = check_file(graph.parent / f"installs-{PRODUCT}.mk")
    log = check_file(root / DIST / "graph.log")
    require(log.stat().st_mtime_ns >= max(p.stat().st_mtime_ns for p in (graph, android, installs)),
            "The graph log predates the generated Soong files")
    lines = [line.strip() for line in re.sub(r"\x1b\[[0-9;]*m", "", log.read_text()).splitlines()]
    complete = f"[100% 381/381] analyzing Android.bp files and generating ninja file at {graph}"
    error = (f"{android}: error: conscrypt-host: Installable device module must have "
             "LOCAL_SOONG_DEX_JAR set")
    done = "build/make/core/soong_java_prebuilt.mk:158: error: done."
    relevant = [line for line in lines if line == complete or
                re.search(r"(?i)\b(?:failed:|error:|fatal:|panic:|ckati failed with:)", line)]
    require(len(relevant) == 5 and relevant[:-1] == [complete, "FAILED:", error, done]
            and re.fullmatch(r"\d\d:\d\d:\d\d ckati failed with: exit status 1", relevant[-1]),
            "Expected completed r74 Soong analysis and only the known conscrypt-host Kati error")
    trace = lines[lines.index(error) + 1:lines.index(done)]
    require(len(trace) == 2 and all(
        re.fullmatch(rf"In file included from {re.escape(str(path))}:\d+:", line)
        for path, line in zip((installs, android), trace)), "Unexpected Kati include trace")
    return sha256_file(graph)


def write_once(path, record):
    with path.open("x") as stream:
        json.dump(record, stream, indent=2, sort_keys=True)
        stream.write("\n")


def combine_script(bundle, root, evidence):
    # Both attempts run identical bytes. Each log stays beside its own script.
    return replace(combine_recipe(bundle, root, evidence), "$DIST_DIR/combine.log",
                   "${0%/*}/combine.log")


def check_ui_log(root, log, *, regenerated):
    lines = [line.strip() for line in re.sub(r"\x1b\[[0-9;]*m", "", log.read_text()).splitlines()
             if line.strip()]
    require(lines and not any(re.search(r"(?i)\b(?:failed|error|fatal|panic)\b", line)
                              for line in lines), "Soong UI log missing or failed")
    steps = [line for line in lines if re.match(r"\[ *\d+%", line) or "regenerate globs shard" in line or
             "analyzing Android.bp" in line or "ninja: no work to do." in line]
    if not regenerated:
        require(steps == ["ninja: no work to do."] and lines[-1] == steps[-1],
                "Expected a clean 'ninja: no work to do.' replay")
        return
    final = ("[100% 1025/1025] analyzing Android.bp files and generating ninja file at "
             + str(root / OUT / "soong/build.ninja"))
    require(len(steps) == 1025 and steps[-1] == final, "Expected one complete glob regeneration")
    for index, line in enumerate(steps[:-1]):
        require(re.fullmatch(rf"\[ *\d+% {index+1}/1025\] regenerate globs shard {index} of 1024",
                             line), "Unexpected glob regeneration sequence")


def graph_hashes(root):
    def digest(name):
        path = root / OUT / name
        if not path.is_file() or path.resolve() != path:
            return None
        return sha256_file(path)
    return digest("soong/build.ninja"), digest("combined.ninja")


def check_transition(root, record, log):
    require(record["ui_status"] == 0 and sha256_file(check_file(log)) == record["ui_log_sha256"],
            "Soong UI failed or its original log changed")
    changed = record["soong_sha256_before"] != record["soong_sha256_after"]
    first = record["phase"] == "combine"
    check_ui_log(root, log, regenerated=first and changed)
    require(record["combined_sha256_after"] and record["soong_sha256_after"],
            "Missing generated graph")
    if first:
        require(record["combined_sha256_before"] is None, "Unexpected prior combined graph")
        if changed:
            return "failed_regeneration"
    else:
        require(not changed and record["combined_sha256_before"] == record["combined_sha256_after"],
                "Soong or combined graph changed during replay")
    return "verified"


def verify_combine(root, before, evidence, *, attempt=None):
    after, combined = graph_hashes(root)
    record = {"soong_sha256_before": before, "soong_sha256_after": after,
              "combined_sha256_before": None, "combined_sha256_after": combined,
              "status": "failed"}
    record.update(attempt or {})
    receipt = evidence / "combine-receipt.json"
    try:
        check_graph(root)
        if attempt:
            record["status"] = check_transition(root, record, evidence / "combine.log")
        require(before == after, "Soong graph changed during combination. Review the failed "
                "first pass before running the explicit recombine phase.")
        require(not os.path.lexists(receipt), "Evidence already recorded")
        record["status"] = "verified"
    except (ValueError, OSError) as exc:
        record["reason"] = str(exc)
        raise
    finally:
        if (attempt or record["status"] == "verified") and not os.path.lexists(receipt):
            write_once(receipt, record)
    print(f"Verified Soong SHA-256 {after} and combined SHA-256 {combined}.")


def read_attempt(root, bundle, phase):
    dist = root / DIST
    request = check_file(dist / (phase + ".json"))
    data = json.loads(request.read_bytes())
    require(re.fullmatch(phase + r"-[a-z0-9_]+", data["directory"]), "Invalid evidence directory")
    evidence = dist / data["directory"]
    receipt = check_file(evidence / "combine-receipt.json")
    record = json.loads(receipt.read_bytes())
    require(record["phase"] == phase and record["request_sha256"] == sha256_file(request)
            and record["soong_sha256_before"] == data["soong_sha256_before"]
            and record["combined_sha256_before"] == data["combined_sha256_before"]
            and data["graph_log_sha256"] == sha256_file(check_file(dist / "graph.log")),
            "Combination request, graph log or receipt changed")
    script = check_file(evidence / "run.sh")
    require(script.read_bytes() == combine_script(bundle, root, evidence).encode()
            and sha256_file(script) == data["recipe_sha256"], "Soong UI recipe changed")
    require(check_transition(root, record, evidence / "combine.log") == record["status"],
            "Inconsistent combination receipt")
    return record, data, sha256_file(receipt)


def recorded_graph(root, bundle, *, replay_env=None):
    """Require the graph files to match a verified attempt or an eligible first pass."""
    check_graph(root)
    for prefix in ("Android", "installs"):
        check_file(root / OUT / "soong" / f"{prefix}-{PRODUCT}.mk")
    first, request, first_sha = read_attempt(root, bundle, "combine")
    repeated = os.path.lexists(root / DIST / "recombine.json")
    if replay_env is not None:
        require(first["status"] == "failed_regeneration" and not repeated,
                "Only a single explicit replay of the failed glob regeneration is permitted")
        require(request["env_sha256"] == replay_env, "The original Soong environment changed")
        latest = first
    elif first["status"] == "failed_regeneration":
        require(repeated, "First pass regenerated Soong. Review the evidence and run recombine.")
        latest, repeat, _ = read_attempt(root, bundle, "recombine")
        require(repeat["first_receipt_sha256"] == first_sha
                and repeat["env_sha256"] == request["env_sha256"]
                and latest["soong_sha256_before"] == first["soong_sha256_after"]
                and latest["combined_sha256_before"] == first["combined_sha256_after"]
                and latest["status"] == "verified", "Replay does not match the failed first pass")
    else:
        require(not repeated and first["status"] == "verified", "Unexpected replay or failed first pass")
        latest = first
    expected = latest["soong_sha256_after"], latest["combined_sha256_after"]
    require(graph_hashes(root) == expected, "Graph files changed since the recorded attempt")
    return (*expected, first_sha)


def run_combination(root, bundle, env, evidence, phase):
    env_sha = hashlib.sha256(json.dumps(env, sort_keys=True).encode()).hexdigest()
    if phase == "combine":
        before, combined, first_sha = combine_preflight(root), None, None
    else:
        before, combined, first_sha = recorded_graph(root, bundle, replay_env=env_sha)
    script = evidence / "run.sh"
    script.write_text(combine_script(bundle, root, evidence))
    subprocess.run(["bash", "-n", script], env=env, cwd=root, check=True)
    request = root / DIST / (phase + ".json")
    write_once(request, {"directory": evidence.name, "recipe_sha256": sha256_file(script),
                         "env_sha256": env_sha, "graph_log_sha256": sha256_file(root / DIST / "graph.log"),
                         "soong_sha256_before": before, "combined_sha256_before": combined,
                         "first_receipt_sha256": first_sha})
    result = subprocess.run(["bash", script, "combine", root], env=env, cwd=root)
    log = evidence / "combine.log"
    attempt = {"phase": phase, "request_sha256": sha256_file(request),
               "combined_sha256_before": combined, "ui_status": result.returncode,
               "ui_log_sha256": sha256_file(log) if log.is_file() and not log.is_symlink() else None}
    verify_combine(root, before, evidence, attempt=attempt)


def select_variant(rows, root):
    """Find one matching pair of stripped and unstripped vendor outputs."""
    directory = root / OUT / MODULE
    found = {}
    for row in rows:
        if SERVICE not in row:
            continue
        path, sep, _ = row.partition(": ")
        if not sep or not path.startswith(str(directory) + "/"):
            continue
        variant, _, leaf = path[len(str(directory)) + 1:].partition("/")
        if VARIANT.fullmatch(variant) and leaf in (SERVICE, "unstripped/" + SERVICE):
            found.setdefault(variant, set()).add(leaf)
    require(len(found) == 1, f"Expected exactly one x86_64 vendor API 33 CFI variant, found {list(found)}")
    variant, leaves = next(iter(found.items()))
    require(len(leaves) == 2, "Both stripped and unstripped CFI outputs are required")
    return variant


def ninja(root, env, args, output):
    binary = root / "prebuilts/build-tools/linux-x86/bin/ninja"
    cmd = [binary, "-f", root / OUT / "combined.ninja", "-w", "dupbuild=err", *args]
    with output.open("xb") as file:
        if args == ["-t", "targets", "all"]:
            # A large source graph can enumerate millions of unrelated targets.
            with subprocess.Popen(cmd, env=env, cwd=root, stdout=subprocess.PIPE) as proc:
                marker = SERVICE.encode()
                for line in proc.stdout:
                    if marker in line:
                        file.write(line)
                require(proc.wait() == 0, "Ninja could not enumerate the actual graph")
        else:
            subprocess.run(cmd, env=env, cwd=root, stdout=file, check=True)


def command_policy(bundle):
    """Keep the original compile/link checks, changing only architecture names."""
    source = pinned(bundle, "validate_hal.py")
    checks = source[source.index("def sanitizer_flags("):source.index("def validate_source(")]
    for token, count in (("arm64", 2), ("aarch64", 3), ("ARM64", 1), ("AArch64", 1)):
        checks = replace(checks, token, "x86_64", count)
    return '''import hashlib, json, re, sys
from pathlib import Path
SERVICE = "android.hardware.bluetooth@1.1-service.sim"

def require(condition, message):
    if not condition:
        raise ValueError(message)

''' + checks + '''
data = json.loads(Path(sys.argv[1]).read_bytes())
require(data["origin"] == "expanded_target_ninja_commands", "Expected actual Ninja commands")
result = validate_commands(data["commands"])
print(json.dumps(result, indent=2, sort_keys=True))
'''


def capture_commands(root, bundle, env, targets, evidence):
    commands = evidence / "commands.txt"
    expanded = evidence / "commands.json"
    ninja(root, env, ["-t", "commands", *targets], commands)
    pinned(bundle, "capture_target_commands.py")
    subprocess.run(["python3", "-I", "-B", bundle / "capture_target_commands.py",
                    "--source-root", root, "--input", commands, "--output", expanded],
                   env=env, cwd=root, check=True)
    policy = evidence / "check-commands.py"
    policy.write_text(command_policy(bundle))
    result = subprocess.check_output(["python3", "-I", "-B", policy, expanded], env=env, cwd=root)
    (evidence / "command-checks.json").write_bytes(result)
    print("Compiler command checks passed. ELF, source and runtime qualification remain separate.")


def select(root, env, evidence):
    check_graph(root)
    inventory = evidence / "targets.txt"
    ninja(root, env, ["-t", "targets", "all"], inventory)
    with inventory.open(errors="replace") as rows:
        variant = select_variant(rows, root)
    prefix = root / OUT / MODULE / variant
    targets = [prefix / SERVICE, prefix / "unstripped" / SERVICE]
    record = {"variant": variant, "outputs": [str(path) for path in targets]}
    (evidence / "selection.json").write_text(json.dumps(record, indent=2) + "\n")
    print(json.dumps(record), flush=True)
    env["XENOID_BT_VARIANT"] = variant
    return targets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=DEFAULT_BUNDLE)
    parser.add_argument("phase", choices=("patch", "graph", "combine", "recombine", "select",
                                           "host", "build", "commands"))
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    require(platform.system() == "Linux" and platform.machine() == "x86_64",
            "The pinned AOSP prebuilts require a Linux x86_64 builder")
    root = args.source
    bundle = args.bundle.resolve(strict=True)
    # Keep compiler flags, Python optimization switches and Ninja overrides
    # from a caller's shell out of this build.
    env = {k: os.environ[k] for k in ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "TERM") if k in os.environ}
    env.update(LC_ALL="C.UTF-8", LANG="C.UTF-8", GIT_NO_LAZY_FETCH="1")
    status = check_source(root, bundle, env, args.phase == "patch")
    if args.phase == "patch":
        print(json.dumps(status))
        return
    dist = root / DIST
    dist.mkdir(exist_ok=True)
    evidence = Path(tempfile.mkdtemp(prefix=args.phase + "-", dir=dist))
    print(f"Evidence directory {evidence}", flush=True)
    if args.phase in ("combine", "recombine"):
        return run_combination(root, bundle, env, evidence, args.phase)
    if args.phase == "graph":
        require(not os.path.lexists(dist / "combine.json"), "Preserve the recorded graph log")
    else:
        recorded_graph(root, bundle)
        targets = select(root, env, evidence)
        if args.phase == "select":
            return
        if args.phase == "commands":
            capture_commands(root, bundle, env, targets, evidence)
            return
        if args.phase == "build":
            dry = evidence / "service-dryrun.txt"
            ninja(root, env, ["-n", "-v", *targets], dry)
            with dry.open(errors="replace") as data:
                require(not any("missing dependencies:" in line for line in data),
                        "Selected vendor target has missing dependencies")
            env["NINJA_ARGS"] = "-d keeprsp"
    host = args.phase == "host"
    script = evidence / "run.sh"
    script.write_text(recipe(bundle, root, evidence, host=host))
    subprocess.run(["bash", "-n", script], env=env, cwd=root, check=True)
    subprocess.run(["bash", script, *([] if host else [args.phase, root])],
                   env=env, cwd=root, check=True)
    if args.phase == "build":
        require(all(p.is_file() and not p.is_symlink() and p.stat().st_size for p in targets),
                "The selected build did not produce both service files")
        print("Build complete. Run commands and perform independent x86_64 qualification before any deployment.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Bluetooth build stopped: {error}") from None
