#!/usr/bin/env python3
"""Build original Xenoid Android 13 AIDL services and radio library for x86_64."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[2]
REVISION = "c07e56b4aef8cd7e4d56eed11c84781369d29997"
ARCHIVE = "f6e08f92d8bdd369ffa25e92a2e16591b9677fff986f3685b2e03e5b322e46de"
IMAGE = "redroid/redroid@sha256:36d6d21bcf7e92d78eabaa6f1748e5cf0e9fb15176c0091794168be012c5c22e"
NDK = "27.2.12479018"
AIDL = "35.0.0"
RIL = "native/xenoid-ril/xenoid_ril.c"
RIL_BASE = "8fd896bc7834963dfbcc284a2b5cae1fa2f495002f0460d05e064a47994a59ea"
RIL_OVERLAY = "ac7b97f82e81bb1ca5f940146c12de0b19d76760783fe18c8637bcd59c26576b"

# ARM64 checksum in the original platform resolver, then the x86_64 checksum
# from /system/lib64 on the manager's pinned ReDroid Android 13 amd64 image.
PINS = {
    "libbinder_ndk.so": ("662b165fbca2d32a60e75622d33886351a10cb989c16adcdc20d318541b35ca1",
                         "ccfaa96b449bda79b036fbb94a3a2d30294e792582f2ff3f9fb95b82881bf87e"),
    "libcamera_metadata.so": ("254eefcecd8df257e54046d3cfdd10a673209b0f90258215f99266a73c6e97d0",
                              "6c381c47248a07d262b1cf372c8bf98da932cbbbe197e07f880ec4f9764c89bc"),
}
# Owner, upstream build script, generated AIDL translation units and output paths.
TARGETS = {
    "xenoid-sensorshal": ("sensors-hal", 12, ("xenoid-sensorshal", "android.hardware.sensors.ISensors.xml")),
    "xenoid-camerahal": ("camera-hal", 166, ("android.hardware.camera.provider-service-aidl",
                                           "android.hardware.camera.provider.ICameraProvider.xml",
                                           "media_profiles_V1_0.xml")),
    "xenoid-radio-config": ("radio-config", 11, ("android.hardware.radio.config-service.xenoid",
                                               "android.hardware.radio.config.IRadioConfig.xml")),
    "xenoid-ril": ("ril", 0, ("libxenoid-ril.so", "xenoid-ril-profile-test",
                              "android.hardware.radio.IRadio.xml")),
}
SCRIPTS = {"scripts/build-" + recipe + ".sh" for recipe, _, _ in TARGETS.values()} | {
    "scripts/android-sdk-root.sh", "scripts/platform-libs.sh",
    "scripts/hal-build-lib.sh", "scripts/sanitize-aidl-output.py",
}


def verified(path: Path, expected: str) -> bytes:
    if not path.is_file() or path.stat().st_size > 12_000_000:
        raise ValueError(f"Missing or oversized input: {path.name}")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Incorrect SHA-256 for {path.name}")
    return data


def prepare(tree: Path, archive: Path, libs: Path):
    if (ROOT / "multiarch/image.txt").read_text().strip() != IMAGE:
        raise ValueError("Revalidate the platform libraries for this ReDroid image")
    prefix = f"xenoid-{REVISION}/"
    with tarfile.open(fileobj=io.BytesIO(verified(archive, ARCHIVE)), mode="r:gz") as source:
        for member in source:
            if not member.name.startswith(prefix) or not member.isfile():
                continue
            name = member.name[len(prefix):]
            parts = name.split("/")
            if any(part in ("", ".", "..") for part in parts):
                raise ValueError("Unsafe source archive member")
            if name not in SCRIPTS and not (len(parts) > 2 and parts[0] == "native"
                                            and parts[1] in TARGETS):
                continue
            path = tree / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with source.extractfile(member) as original, path.open("xb") as target:
                shutil.copyfileobj(original, target)
            if name in SCRIPTS:
                path.chmod(0o700)

    # The manager's only source overlay for these four targets.
    verified(tree / RIL, RIL_BASE)
    (tree / RIL).write_bytes(verified(ROOT / "nativebundle/source" / RIL, RIL_OVERLAY))
    resolver = tree / "scripts/platform-libs.sh"
    text = resolver.read_text()
    for name, (old, new) in PINS.items():
        if text.count(old) != 1:
            raise ValueError(f"Unexpected platform library pin for {name}")
        text = text.replace(old, new)
        cache = tree / ".xenoid/cache/platform-libs" / new
        cache.mkdir(parents=True)
        (cache / name).write_bytes(verified(libs / name, new))
    resolver.write_text(text)


def readelf(tools: Path, path: Path) -> str:
    output = subprocess.check_output(
        [tools / "llvm-readelf", "-h", "-l", "-d", "--dyn-syms", "--wide", path],
        env={**os.environ, "LC_ALL": "C"}, text=True)
    for check in (r"^\s*Class:\s+ELF64$", r"^\s*Type:\s+DYN\b",
                  r"^\s*Machine:\s+Advanced Micro Devices X86-64$"):
        if not re.search(check, output, re.MULTILINE):
            raise ValueError(f"Expected x86_64 ELF64 DYN: {path.name}")
    return output


def inspect(tools: Path, result: Path):
    files = {}
    for owner, (_, count, names) in TARGETS.items():
        for name in names:
            relative = "native/" + owner + "/" + name
            path = result / relative
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Missing regular output: {relative}")
            data = path.read_bytes()
            info = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            files[relative] = info
            if path.suffix == ".xml":
                root = ET.fromstring(data)
                if name != "media_profiles_V1_0.xml":
                    hal = root.find("hal")
                    fmt = "aidl" if count else "hidl"
                    if (root.tag != "manifest" or hal is None or hal.get("format") != fmt
                            or not name.startswith(str(hal.findtext("name")) + ".")):
                        raise ValueError(f"Unexpected VINTF fragment: {name}")
                    info.update(format=fmt, service=hal.findtext("name"), version=hal.findtext("version"))
                continue

            text = readelf(tools, path)
            needed = set(re.findall(r"\(NEEDED\).*?\[([^]]+)\]", text))
            interp = re.findall(r"Requesting program interpreter: ([^]]+)", text)
            if ("libc++_shared.so" in needed or "(TEXTREL)" in text or "(RUNPATH)" in text
                    or "(RPATH)" in text or "libc.so" not in needed or "liblog.so" not in needed):
                raise ValueError(f"Unexpected linker metadata: {name}")
            library = path.suffix == ".so"
            if interp != ([] if library else ["/system/bin/linker64"]):
                raise ValueError(f"Incorrect Android interpreter: {name}")
            if library and (not re.search(r"GLOBAL\s+DEFAULT\s+\d+\s+RIL_Init$", text, re.M)
                            or re.findall(r"\(SONAME\).*?\[([^]]+)\]", text) != [name]):
                raise ValueError("Missing RIL entry point or incorrect SONAME")
            if count:
                imports = set(re.findall(r"\bUND\s+([^@\s]+)", text))
                if ("libbinder_ndk.so" not in needed or
                        not {"AServiceManager_addService", "ABinderProcess_joinThreadPool"} <= imports):
                    raise ValueError(f"Missing Android Binder service API: {name}")
                if owner == "xenoid-camerahal" and ("libcamera_metadata.so" not in needed or
                                                     "allocate_camera_metadata" not in imports):
                    raise ValueError("Missing Android camera metadata API")
            info.update(machine="X86-64", elf_class=64, interpreter=interp or None,
                        needed=sorted(needed))
    return files


def compile_targets(tree, result, sdk, ndk, jobs):
    env = {**os.environ, "ANDROID_HOME": str(sdk), "ANDROID_NDK_HOME": str(ndk),
           "XENOID_BUILD_JOBS": str(jobs), "PYTHONDONTWRITEBYTECODE": "1",
           "TMPDIR": str(tree), "LC_ALL": "C"}
    generated = {}
    for owner, (recipe, count, names) in TARGETS.items():
        script = tree / "scripts" / f"build-{recipe}.sh"
        subprocess.run(["bash", script, "x86_64"], cwd=tree, env=env, check=True,
                       stdout=subprocess.DEVNULL)
        src = tree / "native" / owner
        units = len(list((src / "gen").rglob("*.cpp")))
        if units != count:
            raise ValueError(f"Unexpected generated AIDL source count in {owner}: {units}")
        generated[owner] = units
        dest = result / "native" / owner
        dest.mkdir(parents=True)
        for name in names:
            shutil.copyfile(src / name, dest / name)
            (dest / name).chmod(0o644 if name.endswith(".xml") else 0o755)
    return generated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", default=os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT"))
    parser.add_argument("--archive", type=Path, help="pinned Umiade/xenoid codeload archive")
    parser.add_argument("--libs", type=Path, help="directory containing the two pinned amd64 platform libraries")
    parser.add_argument("--jobs", type=int, default=2)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--out", type=Path, help="new directory outside the checkout")
    action.add_argument("--inspect", type=Path, help="repeat offline ELF and manifest checks")
    args = parser.parse_args()
    if not args.sdk:
        parser.error("Provide --sdk or set ANDROID_HOME")
    sdk = Path(args.sdk).resolve()
    ndk = sdk / "ndk" / NDK
    if f"Pkg.Revision = {NDK}" not in (ndk / "source.properties").read_text().splitlines():
        raise ValueError("Expected Android NDK " + NDK)
    tools = next((p.parent for p in (ndk / "toolchains/llvm/prebuilt").glob("*/bin/llvm-readelf")), None)
    if not tools:
        raise ValueError("NDK llvm-readelf not found")

    if args.inspect:
        files = inspect(tools, args.inspect)
        report = json.loads((args.inspect / "report.json").read_text())
        if report["files"] != files:
            raise ValueError("The HAL outputs have changed since this build")
    else:
        if not args.archive or not args.libs or not 1 <= args.jobs <= 32:
            parser.error("Provide --archive, --libs and a job count from 1 to 32")
        if not os.access(sdk / "build-tools" / AIDL / "aidl", os.X_OK):
            raise ValueError("Install Android SDK Build Tools " + AIDL + " including aidl")
        out = args.out.absolute()
        if os.path.lexists(out) or ROOT in out.resolve().parents:
            raise ValueError("Use a new directory outside the checkout")
        # The pinned upstream shell helper places a quoted scratch path in its trap.
        if "'" in str(out.resolve().parent):
            raise ValueError("The build directory cannot contain single quotes")
        with tempfile.TemporaryDirectory(dir=out.parent, prefix=".hal-") as tmp:
            tree = Path(tmp).resolve()
            result = tree / "result"
            result.mkdir(mode=0o700)
            prepare(tree, args.archive, args.libs)
            generated = compile_targets(tree, result, sdk, ndk, args.jobs)
            report = {"scope": "build-and-inspect", "runtime_tested": False, "image": IMAGE,
                      "upstream_commit": REVISION, "archive_sha256": ARCHIVE,
                      "ril_overlay_sha256": RIL_OVERLAY, "ndk": NDK, "build_tools": AIDL,
                      "platform_sha256": {name: pin for name, (_, pin) in PINS.items()},
                      "generated_aidl_cpp": generated, "files": inspect(tools, result)}
            (result / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
            result.rename(out)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, tarfile.TarError, ET.ParseError,
            subprocess.CalledProcessError) as error:
        raise SystemExit(f"HAL build failed: {error}") from None
