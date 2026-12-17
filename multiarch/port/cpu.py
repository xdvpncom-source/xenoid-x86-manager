"""Small, bounded changes to the verified Xenoid source tree for Linux amd64."""
from __future__ import annotations

import hashlib
from pathlib import Path

ARM = "sha256:5a42a569ee1d7c71796c0385e906cbaa4c3e0a162a56d9f26b29bdb1befac13b"
AMD64 = "sha256:36d6d21bcf7e92d78eabaa6f1748e5cf0e9fb15176c0091794168be012c5c22e"
IMAGE = "redroid/redroid@" + AMD64
TAG = "redroid/redroid:13.0.0_64only-latest"
ABILIST = "x86_64,arm64-v8a"
# Redroid's native bridge advertises arm64-v8a as a secondary app ABI.
# It does not change the required ELF machine for native system components.
PROFILE = [
    ('"abi": "arm64-v8a"', '"abi": "x86_64"'),
    ('"abilist": "arm64-v8a"', f'"abilist": "{ABILIST}"'),
    ('"abilist64": "arm64-v8a"', f'"abilist64": "{ABILIST}"'),
    ('"bionic_arch": "arm64"', '"bionic_arch": "x86_64"'),
    ('"dalvik_isa_arm64": "arm64"', '"dalvik_isa_arm64": "x86_64"'),
]


def edit(path, *replacements):
    text = path.read_text(encoding="utf-8")
    for change in replacements:
        before, after = change[:2]
        count = change[2] if len(change) == 3 else 1
        if text.count(before) != count:
            raise ValueError(f"{path.name}: unexpected occurrence count for {before!r}")
        text = text.replace(before, after)
    if path.suffix == ".py" or path.name == "xenoid-fleet":
        compile(text, str(path), "exec")
    path.write_text(text, encoding="utf-8")


def apply(root: Path):
    tree = root / "upstream"
    src = tree / "src/xenoid"
    scripts = tree / "scripts"
    # Preserve the smoke contract's complete set of source checks.
    owners = [src / name for name in ("config.py", "backend.py", "cli.py")]
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in owners}
    edit(src / "config.py",
         (TAG, IMAGE), (ARM, AMD64),
         ('backend: str = "colima-docker"', 'backend: str = "linux-docker"'),
         ('cfg.backend not in {"colima-docker", "macos-colima", "linux-docker"}',
          'cfg.backend != "linux-docker"'),
         ('graphics_renderer: Optional[str] = "Mali-G78"', 'graphics_renderer: Optional[str] = None'),
         ('if value.get("graphics_renderer") == "Mali-G78":', 'if value.get("graphics_renderer") is None:'),
         ('    validate_image_reference(cfg.image)\n',
          '    if renderer is not None:\n'
          '        raise InstanceError("graphics_renderer_invalid", "amd64 requires the native renderer")\n'
          '    validate_image_reference(cfg.image)\n'))
    edit(src / "runtime_image.py",
         ('"arm64"', '"amd64"', 4), ('linux/arm64', 'linux/amd64', 2),
         ('        _require_exact_archive_json_fields(platform, _OCI_PLATFORM_FIELDS)',
          '        _require_exact_archive_json_fields(platform, _OCI_PLATFORM_FIELDS)\n'
          '        if platform.get("architecture") != "amd64" or platform.get("os") != "linux":\n'
          '            raise RuntimeImageError("runtime_image_archive_layout_invalid")'),
         ('    image = _require_exact_archive_json_fields(value, _IMAGE_CONFIG_FIELDS)',
          '    image = _require_exact_archive_json_fields(value, _IMAGE_CONFIG_FIELDS)\n'
          '    if image.get("architecture") != "amd64" or image.get("os") != "linux":\n'
          '        raise RuntimeImageError("runtime_image_archive_layout_invalid")'),
         ('or image.get("Architecture") != "amd64":',
          'or image.get("Architecture") != "amd64" or image.get("Os") != "linux":'),
         ('        buildx = self._run(self.docker_argv + ("buildx", "version"),',
          '        try:\n'
          '            engine = json.loads(docker.stdout)["Server"]\n'
          '            if engine["Os"] != "linux" or engine["Arch"] != "amd64":\n'
          '                raise RuntimeImageError("runtime_image_builder_unsupported")\n'
          '        except (KeyError, ValueError, TypeError) as exc:\n'
          '            raise RuntimeImageError("runtime_image_builder_unavailable") from exc\n'
          '        buildx = self._run(self.docker_argv + ("buildx", "version"),'),
         ('if architecture != "amd64":',
          'if architecture != "amd64" or inspected.get("Os") != "linux":'),
         ('        raw_repo_digests = inspected.get("RepoDigests") or []',
          f'        if reference == "{IMAGE}" and image_id != "{AMD64}":\n'
          '            raise RuntimeImageError("runtime_image_base_identity_invalid")\n'
          '        raw_repo_digests = inspected.get("RepoDigests") or []'))
    edit(src / "backend.py",
         ('Check("host", True,', 'Check("host", info["system"] == "Linux" and info["machine"] in {"x86_64", "amd64"},'),
         ('        if self.engine_reachable():\n            return {"ok": True, "started": False}',
          '        info = host_info()\n'
          '        if info["system"] != "Linux" or info["machine"] not in {"x86_64", "amd64"}:\n'
          '            return {"ok": False, "error": "host_architecture_invalid", "message": "Linux amd64 required"}\n'
          '        engine = self._engine_platform()\n'
          '        if engine is not None and engine != "linux/amd64":\n'
          '            return {"ok": False, "error": "engine_architecture_invalid", "message": "Native Linux amd64 Docker required"}\n'
          '        if engine == "linux/amd64":\n            return {"ok": True, "started": False}'),
         ('        """True when the configured Docker engine answers a bounded probe."""\n'
          '        if which("docker") is None:\n            return False',
          '        """Require a native Linux amd64 engine."""\n'
          '        return self._engine_platform() == "linux/amd64"\n\n'
          '    def _engine_platform(self) -> Optional[str]:\n'
          '        if which("docker") is None:\n            return None'),
         ('"{{.Server.Version}}"', '"{{.Server.Os}}/{{.Server.Arch}}"'),
         ('        return proc.returncode == 0\n\n    def ensure_engine_started',
          '        return proc.stdout.strip() if proc.returncode == 0 else None\n\n    def ensure_engine_started'),
         ('            "create",\n            "--privileged",',
          '            "create",\n            "--platform=linux/amd64",\n            "--pull=never",\n            "--privileged",'),
         ('elif info["system"] == "Linux" and info["machine"] not in {"arm64", "aarch64"}:',
          'elif info["system"] == "Linux" and info["machine"] not in {"x86_64", "amd64"}:'),
         ('"linux-arm"', '"linux-amd64"'), ('Use a Linux ARM host', 'Use a Linux x86_64 host'),
         ('str(image.get("Architecture") or "") not in {"arm64", "aarch64"}',
          'str(image.get("Architecture") or "") != "amd64" or image.get("Os") != "linux"'),
         ('str(current_image.get("Architecture") or "")\n            not in {"arm64", "aarch64"}',
          'str(current_image.get("Architecture") or "") != "amd64" or current_image.get("Os") != "linux"'),
         ('image.get("Architecture") not in {"arm64", "aarch64"}',
          'image.get("Architecture") != "amd64" or image.get("Os") != "linux"'),
         ('str(abilist.get("stdout") or "").strip() == "arm64-v8a"',
          f'str(abilist.get("stdout") or "").strip() == "{ABILIST}"'),
         ('native/xenoid-rootd/xenoid-rootd-arm64', 'native/xenoid-rootd/xenoid-rootd-x86_64'),
         ('        arch = "arm64" if abi and ("arm64" in abi or "aarch64" in abi) else "x86_64"',
          '        if abi != "x86_64":\n            return failure("rootd_unavailable")\n        arch = "x86_64"'),
         ('require_arm64_elf', 'require_x86_64_elf', 11),
         ('machine = "arm64" if machine_number == 183', 'machine = "x86_64" if machine_number == 62'),
         (r'header[4:5] != b"\x02"', r'header[4:6] != b"\x02\x01"'),
         ('or machine != "arm64"', 'or machine != "x86_64"'),
         ('fields[3] != "183"', 'fields[3] != "62"'),
         ('"architecture": "arm64" if fields[3] == "183"', '"architecture": "x86_64" if fields[3] == "62"'),
         ('.get("architecture") == "arm64"', '.get("architecture") == "x86_64"', 3),
         ('.get("architecture") != "arm64"', '.get("architecture") != "x86_64"'))
    edit(src / "cli.py",
         ('native/xenoid-netctl/xenoid-netctl-x86_64', 'native/xenoid-netctl/xenoid-netctl'),
         ('"install-macos-runtime.sh"', '"install-linux-amd64-runtime.sh"'),
         ('install macOS runtime dependencies via Homebrew and start Colima',
          'pull and verify the pinned ReDroid image on a prepared Linux amd64 host'),
         (' (e.g. examples/config-macos-colima.json)', ' (Linux Docker)'),
         ('manage the reported GLES renderer label (software backend is unchanged)',
          'manage the native GLES renderer on Linux amd64'))
    edit(src / "util.py",
         ('aarch64-linux-android21-clang', 'x86_64-linux-android21-clang', 2),
         ('ndk.glob("toolchains/llvm/prebuilt/*/bin/', 'ndk.glob("toolchains/llvm/prebuilt/linux-x86_64/bin/'))
    edit(src / "gates.py", ('libexec/ld-linux-aarch64.so.1', 'libexec/ld-linux-x86-64.so.2'))
    edit(src / "artifacts.py",
         ('machine: str | None = "AArch64"', 'machine: str | None = "X86_64"'),
         ('("scripts/build-native-rootd.sh",),', '("scripts/build-native-rootd.sh", "x86_64"),'),
         ('            _out("native/xenoid-rootd/xenoid-rootd-arm64"),\n', ''),
         ('("scripts/build-native-netctl.sh",),', '("scripts/build-native-netctl.sh", "x86_64"),'),
         (', "arm64"', ', "x86_64"', 17),
         ('libxenoid_shim-arm64.so', 'libxenoid_shim-x86_64.so'),
         ('if expected_machine is not None and machine != expected_machine:',
          'if expected_machine is not None and (machine != expected_machine or byte_order != "<"):'),
         ('aarch64-linux-android*-clang', 'x86_64-linux-android*-clang'),
         ('ndk.glob("toolchains/llvm/prebuilt/*/bin/', 'ndk.glob("toolchains/llvm/prebuilt/linux-x86_64/bin/', 2),
         ('aarch64-linux-gnu-gcc', 'x86_64-linux-gnu-gcc', 2))
    edit(src / "cold_profile.py", *PROFILE)
    for product in ("bluejay", "raven"):
        edit(tree / f"examples/fingerprints/pixel-{product}-android13.json", *PROFILE)
    edit(scripts / "import-pixel-template.py",
         ('    if build["abi"] != "arm64-v8a" or build["abilist"] != "arm64-v8a" or build["abilist64"] != "arm64-v8a":',
          '    if (build["abi"] != "x86_64" or build["bionic_arch"] != "x86_64"\n'
          '            or build["dalvik_isa_arm64"] != "x86_64"\n'
          f'            or build["abilist"] != "{ABILIST}" or build["abilist64"] != "{ABILIST}"):'),
         ('Xenoid production runtime is arm64-v8a only', 'expected Linux amd64 ReDroid native and bridge ABIs'))
    edit(tree / "profiles/runtime-v1/scripts/patch-runtime-props.py",
         ('"test-keys", "x86_64")', '"test-keys")'))
    edit(scripts / "redroid-preflight.sh",
         ('"$ARCH" == aarch64 || "$ARCH" == arm64', '"$ARCH" == x86_64 || "$ARCH" == amd64'),
         ('linux_arm', 'linux_amd64', 2), ('Linux ARM server', 'Linux x86_64 server'), (TAG, IMAGE))
    linux_scripts(tree)
    edit(scripts / "google_services_smoke_contract.py",
         *((before[p], hashlib.sha256(p.read_bytes()).hexdigest()) for p in owners))
    edit(root / "xenoid-fleet",
         ('bluejay-linux-arm.json', 'bluejay-linux-amd64.json'),
         (ARM, AMD64), ('linux/arm64', 'linux/amd64'),
         ('image.get("Architecture") != "arm64"', 'image.get("Architecture") != "amd64"'),
         ('graphics = {"renderer_label": "Mali-G78"}', 'graphics = {"renderer_label": None}'),
         ('if graphics["renderer_label"] == "Mali-G78":', 'if graphics["renderer_label"] in (None, "native"):'),
         ('invalid ARM64 root filesystem', 'invalid amd64 root filesystem'))
    profile = root / "defaults/bluejay-linux-arm.json"
    edit(profile, (ARM, AMD64), *PROFILE)
    profile.rename(root / "defaults/bluejay-linux-amd64.json")
    example = tree / "examples/config-linux-amd64.json"
    with example.open("x", encoding="utf-8") as stream:
        stream.write((root / "defaults/bluejay-linux-amd64.json").read_text(encoding="utf-8"))


def linux_scripts(tree: Path):
    scripts = tree / "scripts"
    # Both original context generators are used. The Bluejay profile selects
    # profiles/runtime-v1 while a plain instance uses the scripts directory.
    for generator in (scripts / "make-runtime-context.sh",
                      tree / "profiles/runtime-v1/scripts/make-runtime-context.sh"):
        edit(generator,
             (TAG, IMAGE),
             ('create "$IMAGE" 2>/dev/null', 'create --platform=linux/amd64 --pull=never "$IMAGE" 2>/dev/null'))
    edit(scripts / "make-rootfs-image.sh",
         ('''digest="$("${DOCKER[@]}" image inspect "$SRC_IMAGE" --format '{{.Id}}')"''',
          '''identity="$("${DOCKER[@]}" image inspect "$SRC_IMAGE" --format '{{.Os}}/{{.Architecture}} {{.Id}}')"
[[ "$identity" == "linux/amd64 "* ]] || { echo "rootfs requires a Linux amd64 image" >&2; exit 1; }
digest="${identity#linux/amd64 }"'''),
         ('create "$SRC_IMAGE"', 'create --platform=linux/amd64 --pull=never "$digest"'))
    edit(scripts / "android-sdk-root.sh",
         ('for tag in darwin-arm64 darwin-x86_64 linux-x86_64; do',
          '''local tags=(darwin-arm64 darwin-x86_64)
  if [[ "$(uname -s)" == Linux ]]; then tags=(linux-x86_64); fi
  for tag in "${tags[@]}"; do'''))
    edit(scripts / "redroid-preflight.sh",
         ('add_check host true "$OS $ARCH" ""',
          '''if [[ "$OS" == Linux && ( "$ARCH" == x86_64 || "$ARCH" == amd64 ) ]]; then
  add_check host true "$OS $ARCH" ""
else
  add_check host false "$OS $ARCH" "use a Linux amd64 host"
  printf '{"ok":false,"checks":[%s]}\\n' "${checks[0]}"
  exit 1
fi'''),
         ('  if BUILDX_VERSION=',
          '''  if [[ "$("$DOCKER_BIN" version --format '{{.Server.Os}}/{{.Server.Arch}}' 2>/dev/null)" == linux/amd64 ]]; then
    add_check docker_platform true "linux/amd64" ""
  else
    add_check docker_platform false "incompatible or unavailable" "use a native Linux amd64 Docker engine"
  fi
  if BUILDX_VERSION='''))
    installer = scripts / "install-linux-amd64-runtime.sh"
    with installer.open("x", encoding="utf-8") as stream:
        stream.write(_INSTALL_RUNTIME.replace("@IMAGE@", IMAGE).replace("@ID@", AMD64))
    installer.chmod(0o755)


_INSTALL_RUNTIME = r'''#!/usr/bin/env bash
# Host packages and licenses are managed by the outer Xenoid installer.
set -euo pipefail
image="@IMAGE@"
if [[ $# == 1 && $1 == --dry-run ]]; then
  echo "Verify a native Linux amd64 Docker engine and Buildx"
  echo "docker pull --platform=linux/amd64 $image"
  echo "Verify the image OS, architecture, Docker ID and repository digest"
  exit 0
fi
[[ $# == 0 ]] || exit 2
[[ "$(uname -s)" == Linux && "$(uname -m)" =~ ^(x86_64|amd64)$ ]] ||
  { echo "Linux amd64 required" >&2; exit 1; }
endpoint="${DOCKER_HOST:-}"
if [[ -n "${DOCKER_CONTEXT:-}" || -z "$endpoint" ]]; then
  endpoint="$(docker context inspect --format '{{(index .Endpoints "docker").Host}}')"
fi
[[ "$endpoint" == unix:///* ]] ||
  { echo "local Docker socket required for runtime installation" >&2; exit 1; }
[[ "$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}')" == linux/amd64 ]] ||
  { echo "native Linux amd64 Docker required" >&2; exit 1; }
docker buildx version
docker pull --platform=linux/amd64 "$image"
docker image inspect "$image" | python3 -c '
import json, sys
images = json.load(sys.stdin)
if not isinstance(images, list) or len(images) != 1 or not isinstance(images[0], dict):
    sys.exit("invalid Docker image inspection result")
image = images[0]
digests = image.get("RepoDigests")
if (image.get("Architecture") != "amd64" or image.get("Os") != "linux"
        or image.get("Id") != "@ID@" or not isinstance(digests, list)
        or sys.argv[1] not in digests):
    sys.exit("incorrect ReDroid base image identity")
print("Verified", sys.argv[1])
' "$image"
'''
