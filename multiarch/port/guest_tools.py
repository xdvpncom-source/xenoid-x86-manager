"""Adapt stock Android tool builds in an isolated x86_64 Xenoid v4 checkout.

The staged catalog selects x86_64 for rootd, netctl, svcman, pivot and
coldSeed. The generic static builder already supports both pre-init tools.
The loader uses the original unsuffixed names for netctl and svcman.
"""
from __future__ import annotations

import hashlib
from pathlib import Path


_INPUT_COMPILER = "aarch64-linux-android21-clang"
_X86_COMPILER = "x86_64-linux-android21-clang"
_SUPPORTED = '''ARCH="${1:-x86_64}"
case "$ARCH" in
    arm64|aarch64|x86_64) ;;
    *) echo "Unsupported Android architecture: $ARCH" >&2; exit 64 ;;
esac'''
_PATCHES = {
    # macOS still ships bash 3.2. Under nounset its ordinary array expansion
    # fails when building dynamically linked targets with no extra flags.
    "scripts/build-native-for-arch.sh": (
        "191d6c8a9f17b16392d871b2c8cea202ac8f42230b2e3410908e988e97e4ae03",
        [
            ('"${EXTRA[@]}"', '${EXTRA[@]+"${EXTRA[@]}"}', 1),
        ],
    ),
    "scripts/build-native-input.sh": (
        "104133f77d67ba56a0f9254849be432378650848c9cd38ae06cd5bf45cb5bfbc",
        [
            (_INPUT_COMPILER, _X86_COMPILER, 2),
        ],
    ),
    "native/xenoid-input/Makefile": (
        "907bdb51a73e4fc7f69d2a23f25dfe8bde4d46316da2ee940720d4638bdfe01e",
        [
            ("CC ?= " + _INPUT_COMPILER, "CC = " + _X86_COMPILER, 1),
            ("xenoid-input: xenoid_input.c", "xenoid-input: xenoid_input.c Makefile", 1),
        ],
    ),
    "scripts/build-native-rootd.sh": (
        "58f2f3a8287dd3da64ede68f277101ea37ad386217cf163fa2b413e49fc276dd",
        [
            ('ARCH="${1:-all}"', _SUPPORTED.replace("arm64|aarch64|", "all|arm64|"), 1),
        ],
    ),
    "scripts/build-native-netctl.sh": (
        "a3f96d6d1ba873fc29e284583b683196567b5dcf776551a650554d639aeeb14d",
        [
            ('ARCH="${1:-arm64}"', _SUPPORTED, 1),
            ('[[ "$ARCH" == "x86_64" ]] && OUT="$ROOT/native/xenoid-netctl/xenoid-netctl-x86_64"',
             '[[ "$ARCH" != "x86_64" ]] && OUT="$ROOT/native/xenoid-netctl/xenoid-netctl-arm64"', 1),
        ],
    ),
    "scripts/build-native-svcman.sh": (
        "a5e6d7a06992edf703cc430b83fd29be6c767eee7c7824f4c668dbbde0068899",
        [
            ('ARCH="${1:-arm64}"', _SUPPORTED, 1),
            ('SUF=""; [[ "$ARCH" == x86_64 ]] && SUF="-x86_64"',
             'SUF=""; [[ "$ARCH" != x86_64 ]] && SUF="-arm64"', 1),
        ],
    ),
}


def apply(tree: Path) -> None:
    """Validate the v4 inputs before changing any staged recipe."""
    updates = {}
    for relative, (expected, changes) in _PATCHES.items():
        path = tree / relative
        if not path.is_file() or path.resolve() != tree.resolve() / relative:
            raise ValueError(f"Expected regular Xenoid build source: {relative}")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"Unexpected Xenoid v4 build source: {relative}")
        source = data.decode("utf-8")
        for old, new, count in changes:
            if source.count(old) != count:
                raise ValueError(f"Xenoid v4 build recipe changed: {relative}")
            source = source.replace(old, new)
        updates[path] = source
    for path, source in updates.items():
        path.write_text(source, encoding="utf-8")
