"""Generate the native Linux x86_64 variant of the pinned Fleet toolchain."""
from __future__ import annotations

import hashlib
from pathlib import Path

SOURCE = "5b2c87c997d2e23ec19bdd950e8095a32e6a05f912be49d69fdcbad774aa5bf6"
RUSTUP_X86_64 = "4acc9acc76d5079515b46346a485974457b5a79893cfb01112423c89aeb5aa10"


def apply(tree: Path) -> None:
    script = tree / "install-toolchain.sh"
    if script.is_symlink() or hashlib.sha256(script.read_bytes()).hexdigest() != SOURCE:
        raise ValueError("unexpected Fleet toolchain script")
    src = script.read_text(encoding="utf-8")
    # Linux SDK binaries already target this CPU. Do not configure binfmt,
    # alter system library symlinks, or install a second architecture.
    start = src.index("is_amd64_elf() {")
    end = src.index("sdk_ready() {", start)
    src = src[:start] + src[end:]
    for old, new in [
        ("readonly amd64_library_dir=/usr/x86_64-linux-gnu/lib\n", ""),
        ("ensure_amd64_compatibility\n", ""),
        ("== arm64 ]]", "== amd64 ]]"),
        ("requires Ubuntu ARM64", "requires Ubuntu amd64"),
        ("java-17-openjdk-arm64", "java-17-openjdk-amd64"),
        ("aarch64-unknown-linux-gnu", "x86_64-unknown-linux-gnu"),
        ("9732d6c5e2a098d3521fca8145d826ae0aaa067ef2385ead08e6feac88fa5792", RUSTUP_X86_64),
        ("aarch64-linux-android", "x86_64-linux-android"),
        (" through x86-64 compatibility", ""),
        ('for xenoid_path in "$ANDROID_HOME/cmdline-tools/latest/bin"',
         'for xenoid_path in "$ANDROID_HOME/build-tools/35.0.0" "$ANDROID_HOME/cmdline-tools/latest/bin"'),
    ]:
        if old not in src:
            raise ValueError(f"missing toolchain input {old!r}")
        src = src.replace(old, new)
    script.write_text(src, encoding="utf-8")
    _guest_compilers(tree / "upstream")


def _guest_compilers(tree: Path) -> None:
    specs = {
        "build-keymint.sh": (
            "1c2d04373b676de7df2df80a49455b88eb328db989ba19bf5bbd6cd4b5c01b40",
            [("aarch64-linux-android", "x86_64-linux-android"),
             ("-DANDROID_ABI=arm64-v8a", "-DANDROID_ABI=x86_64"),
             ("!= 183:", "!= 62:"), ("artifact_not_arm64", "artifact_not_x86_64"),
             ("Android 13 ARM64", "Android 13 x86_64")]),
        "build-native-profile.sh": (
            "e0cf85f71cfca8a6044652e809e756ef1afd0e2ba918d67e9a33e73a24f705bd",
            [("aarch64-linux-android21-clang", "x86_64-linux-android21-clang")]),
        "build-proxy-sandbox.sh": (
            "fb7e3011647f3ecfb41920c23da21b3d3c363592292aebfe569358797a1463bb",
            [("aarch64-linux-gnu", "x86_64-linux-gnu"), ("aarch64|arm64", "x86_64|amd64"),
             ("linux/arm64", "linux/amd64"), ("ARM64", "x86_64"), ("!= 183:", "!= 62:")]),
    }
    for name, (digest, changes) in specs.items():
        path = tree / "scripts" / name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"unrecognized v4 tool recipe {name}")
        src = path.read_text(encoding="utf-8")
        for old, new in changes:
            if old not in src:
                raise ValueError(f"unexpected target compiler in {name}")
            src = src.replace(old, new)
        path.write_text(src, encoding="utf-8")
    # Never carry the upstream prebuilt ARM binary into an Intel build.
    sandbox = tree / "native/xenoid-proxy-sandbox/xenoid-proxy-sandbox"
    if sandbox.is_symlink() or hashlib.sha256(sandbox.read_bytes()).hexdigest() != (
        "6fe20e4854522155653c74f2f10e13813bef339b070571e362d0e1f41534dffa"
    ):
        raise ValueError("unexpected upstream sandbox binary")
    sandbox.unlink()
