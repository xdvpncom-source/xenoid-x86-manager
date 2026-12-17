"""Select the x86_64 HAL targets and exact ReDroid Android 13 AMD64 libraries.

Only a private, staged v4 tree is changed. The host's artifact catalog owns
the command arguments and ELF output types. The GLES producer on amd64 is
always the original, byte-identical ANGLE library from the pinned image.
"""
from __future__ import annotations

import hashlib
from pathlib import Path


OLD_IMAGE = "sha256:5a42a569ee1d7c71796c0385e906cbaa4c3e0a162a56d9f26b29bdb1befac13b"
IMAGE = "sha256:36d6d21bcf7e92d78eabaa6f1748e5cf0e9fb15176c0091794168be012c5c22e"
ANGLE_OLD = "8385182775899793a5831cd9535b07b8d993b8582e4c4bbbf58d06e828f5216d"
ANGLE = "9b818f3c23bfb575e807ddd2139dfbfbcf0616ae5586db70f39c535f2cca131d"
ANGLE_SIZE = 8205128
LIBRARIES = {
    "libbinder_ndk.so": ("662b165fbca2d32a60e75622d33886351a10cb989c16adcdc20d318541b35ca1",
                         "ccfaa96b449bda79b036fbb94a3a2d30294e792582f2ff3f9fb95b82881bf87e"),
    "libcamera_metadata.so": ("254eefcecd8df257e54046d3cfdd10a673209b0f90258215f99266a73c6e97d0",
                              "6c381c47248a07d262b1cf372c8bf98da932cbbbe197e07f880ec4f9764c89bc"),
    "libcutils.so": ("7bab7accfb8bf5ff81b245c00b8e4a5efae3127d1ba1edbdfb8eb38a189b884d",
                     "12592627400c94af6d4b9443d6c40aab8bca7871db1ee20a7201913b3afc34e0"),
}

# Input hashes cover the actual overlay, including its manager-owned profile
# composer, frame pacer and runtime renderer checks.
_RECIPES = {
    "sensors-hal": "3d3eb564fa30d5fd29cc09f900bc9c72f847076c052c8ea806f631118c48691e",
    "camera-hal": "f3f92c9ae6fe422a9a97039e3d248d0cab9c48b09171ba6efbe4420d7d86b623",
    "ril": "58cac34e5e3e3c05d9cee7baa3d876df9070c114b00bb921da89a95a271643e9",
    "radio-config": "27ec78de71b8b48a4b3143a7c02a24d7f256d942ae3d515f038f0e2145c86f55",
    "gralloc": "4ade16f199717d5e2e09097c061597afda3ab7dec9910a0d3246206cb4dd237c",
    "hwcomposer": "480845b32e9f905ed6a761f5336ce5b3dddcd1e24967d6a1ac29ea77f3c200bd",
    "profile-hwcomposer": "b4c58de2205b1b38a2846616823d1a3f174b4cf2d14e1ce4b536d61f2bd3c403",
}
_INPUTS = {
    **{f"scripts/build-{name}.sh": sha for name, sha in _RECIPES.items()},
    "scripts/build-profile-pacer.sh": "9d493bfea08b628eb4800ad35fd31597f257136fc7bc43712dc62e2d5396d5c0",
    "scripts/build-native-renderer.sh": "e755d964d2fe93befe927db12ce8afd4ba07488a9d7942c2ceb99dc1986d6fd2",
    "scripts/build-gles-renderer.sh": "e5290fa46970b0aee409f9ca0738819392359686f189d9c63313c0efdfaf7fe0",
    "scripts/platform-libs.sh": "3a9ce17c4fd153e78dc552726bb56ae777165fbb68a771b46098bbd65b366df7",
    "scripts/profile-gles-renderer.py": "48c41ac7fbca6fb98c79e9f1f2ce09ac9e4a89071b6aa95314fb27af1c3e1934",
    "scripts/renderer-platform-library.py": "93d7763db640fae2cdcfa562b8ee401bb3f823b3a0c4c53eac0a47d87b8971ca",
    "src/xenoid/graphics.py": "a0df80a814e539517522d0e505ff9198de4c400e6041ea9b39489d850feba511",
    "src/xenoid/graphics_abi.py": "c367cfefea95de88c4a78566b90cd96d1b8badc4de8a47508fadb0381768446f",
    "native/xenoid-renderer/xenoid_renderer.c": "8ac3f204037c1d3abc6460b28dc8316e25b8adfb48387db0c4544fa3e25448fd",
}
_ARCH = '''ARCH="${1:-x86_64}"
[[ "$ARCH" == x86_64 ]] || { echo "This staged build requires x86_64" >&2; exit 2; }'''

# The old instruction and jump-table checks apply only to AArch64 custom
# labels. For native x86_64 verify the complete input, exact program headers,
# and every byte of the resulting file. No instruction editing is available.
_NATIVE = '''def validate_original(raw):
    require(len(raw) == INPUT_SIZE and digest(raw) == INPUT_SHA256, "unknown_original_build")
    require(raw[:16] == bytes.fromhex("7f454c46020101000000000000000000")
            and struct.unpack_from("<HHI", raw, 16) == (3, 62, 1), "elf_identity_changed")
    offset, entries = headers(raw)
    require(offset == 64 and len(entries) == 10 and sum(p[0] == 6 for p in entries) == 1
            and digest(raw[offset:offset + 10 * PHDR.size]) ==
            "6901442411a24f1960446383a49c1249b340a06d9ff22309d0d087893895ca47",
            "original_headers_changed")


def transform(original, label=None):
    require(label is None, "amd64_requires_native_renderer")
    metadata = {"schema": SCHEMA, "enabled": False, "label": None,
                "original_sha256": INPUT_SHA256, "original_size": INPUT_SIZE,
                "angle_revision": REVISION, "source": SOURCE,
                "reported_name_only": True, "physical_gpu_changed": False,
                "output_sha256": INPUT_SHA256, "output_size": INPUT_SIZE,
                "original_build_id_retained": True}
    verify(original, original, metadata)
    return original, metadata


def verify(original, candidate, metadata):
    validate_original(original)
    require(candidate == original, "native_bytes_changed")
    require(metadata.get("schema") == SCHEMA and metadata.get("enabled") is False
            and metadata["label"] is None and metadata.get("original_sha256") == INPUT_SHA256
            and metadata.get("original_size") == len(original)
            and metadata.get("output_sha256") == digest(candidate)
            and metadata.get("output_size") == len(candidate), "manifest_invalid")
    return {"ok": True, "enabled": False, "output_sha256": digest(candidate)}


'''


def apply(tree: Path) -> None:
    """Check all staged sources before writing to any of them."""
    sources = {}
    for name, digest in _INPUTS.items():
        path = tree / name
        if not path.is_file() or path.resolve() != tree.resolve() / name or path.stat().st_nlink != 1:
            raise ValueError(f"Unsafe staged HAL input: {name}")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Unexpected staged HAL input: {name}")
        sources[name] = data.decode("utf-8")

    def change(name, old, new, count=1):
        if sources[name].count(old) != count:
            raise ValueError(f"Unexpected v4 HAL recipe: {name}")
        sources[name] = sources[name].replace(old, new)

    for name in _RECIPES:
        path = f"scripts/build-{name}.sh"
        change(path, 'ARCH="${1:-arm64}"', _ARCH)
        if name in ("sensors-hal", "camera-hal"):
            change(path, "for arm64.", "for x86_64.")
    path = "scripts/build-profile-pacer.sh"
    change(path, '[[ "${1:-arm64}" == arm64 ]]', '[[ "${1:-x86_64}" == x86_64 ]]')
    change(path, "profile pacer requires ARM64", "profile pacer requires x86_64")
    change(path, "aarch64-linux-android29-clang++", "x86_64-linux-android29-clang++")
    path = "scripts/build-native-renderer.sh"
    change(path, "set -euo pipefail", "set -euo pipefail\n" + _ARCH)
    change(path, '"$OUT/xenoid-renderer" arm64 static', '"$OUT/xenoid-renderer" "$ARCH" static')

    path = "scripts/platform-libs.sh"
    change(path, OLD_IMAGE, IMAGE)
    for old, new in LIBRARIES.values():
        change(path, old, new)
    change(path, '  # Candidate engines', f'  [[ "$IMAGE_ID" == "{IMAGE}" ]] || fail "wrong_amd64_image"\n\n  # Candidate engines')
    change(path, '''if docker --context "$context" image inspect --format '{{.Id}}' "$IMAGE_ID" >/dev/null 2>&1; then''',
           '''if [[ $(docker --context "$context" image inspect --format '{{.Id}} {{.Architecture}}' "$IMAGE_ID" 2>/dev/null) == "$IMAGE_ID amd64" ]]; then''')
    change(path, 'create "$IMAGE_ID"', 'create --platform linux/amd64 "$IMAGE_ID"')

    path = "scripts/renderer-platform-library.py"
    change(path, OLD_IMAGE, IMAGE)
    change(path, '"{{.Id}}", BASE', '"{{.Id}} {{.Architecture}}", BASE')
    change(path, 'probe.stdout.decode().strip() == BASE:', 'probe.stdout.decode().strip() == BASE + " amd64":')
    change(path, '["create", BASE]', '["create", "--platform", "linux/amd64", BASE]')
    for name in (path, "scripts/profile-gles-renderer.py"):
        change(name, "8030848", str(ANGLE_SIZE))
        change(name, ANGLE_OLD, ANGLE)
    path = "scripts/build-gles-renderer.sh"
    change(path, '''LABEL=(--label "${XENOID_GLES_RENDERER-Mali-G78}")
[[ -n "${XENOID_GLES_RENDERER-Mali-G78}" ]] || LABEL=(--native)''',
           '''[[ -z "${XENOID_GLES_RENDERER:-}" ]] || { echo 'Only native ANGLE is supported on amd64' >&2; exit 2; }
LABEL=(--native)''')
    path = "scripts/profile-gles-renderer.py"
    source = sources[path]
    sources[path] = (
        '#!/usr/bin/env python3\n"""Verify the original x86_64 ANGLE library and preserve it byte for byte."""\n'
        + source[source.index("from __future__"):source.index("CASE_VA = ")]
        + source[source.index("PHDR = "):source.index("def normalize_label")]
        + source[source.index("def headers"):source.index("def address_offset")]
        + _NATIVE + source[source.index("def regular"):]
    )
    change(path, 'DEFAULT_LABEL = "Mali-G78"', 'DEFAULT_LABEL = None')
    change("native/xenoid-renderer/xenoid_renderer.c", ANGLE_OLD, ANGLE)
    path = "src/xenoid/graphics.py"
    change(path, ANGLE_OLD, ANGLE)
    change(path, '''    # Rollback still uses a valid candidate object to prove which mount we own.
    return {"XENOID_GLES_RENDERER": getattr(cfg, "graphics_renderer", "Mali-G78") or "Mali-G78"}''',
           '''    if getattr(cfg, "graphics_renderer", None) is not None:
        raise ValueError("graphics_amd64_requires_native_renderer")
    return {"XENOID_GLES_RENDERER": ""}''')
    change(path, 'getattr(self.manager.cfg, "graphics_renderer", "Mali-G78")',
           'getattr(self.manager.cfg, "graphics_renderer", None)', 3)
    change(path, 'or label is not None and manifest.get("label") != label):',
           '''or label is not None or manifest.get("enabled") is not False
                or manifest.get("label") is not None or output.get("sha256") != BASE_SHA256):''')
    path = "src/xenoid/graphics_abi.py"
    change(path, "header[2] == 183", "header[2] == 62")
    change(path, "elf_not_aarch64_dso", "elf_not_x86_64_dso")

    for name, source in sources.items():
        if name.endswith(".py"):
            compile(source, name, "exec")
    for name, source in sources.items():
        (tree / name).write_text(source, encoding="utf-8")
