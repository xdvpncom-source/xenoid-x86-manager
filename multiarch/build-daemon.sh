#!/usr/bin/env bash
# Build the existing standalone Android daemon for a dedicated QA device.
# The build stays distinct from the original release signing identity.
set -euo pipefail
umask 077
[[ $# == 1 && -n $1 && ! -e $1 && ! -L $1 ]] || { echo 'Usage: build-daemon.sh NEW_PRIVATE_DIRECTORY' >&2; exit 2; }
src=$(cd "$(dirname "$0")/.." && pwd -P)
mkdir -m 0700 -- "$1"
out=$(cd "$1" && pwd -P)
build=$(mktemp -d)
trap 'rm -rf -- "$build"' EXIT
commit=c07e56b4aef8cd7e4d56eed11c84781369d29997
archive="$build/upstream.tar.gz"
curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 --max-filesize 12000000 \
  "https://codeload.github.com/Umiade/xenoid/tar.gz/$commit" -o "$archive"
python3 -I -B - "$archive" "$src" "$build" "$commit" <<'PY'
import hashlib, json, shutil, sys, tarfile
from pathlib import Path
archive,src,build = map(Path, sys.argv[1:4])
prefix = 'xenoid-' + sys.argv[4] + '/'
def verify(path, digest):
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit(f"Changed input {path.name}")
verify(archive, 'f6e08f92d8bdd369ffa25e92a2e16591b9677fff986f3685b2e03e5b322e46de')
with tarfile.open(archive, "r:gz") as tree:
    for entry in tree:
        if not entry.name.startswith(prefix):
            continue
        name = entry.name[len(prefix):]
        if not entry.isfile() or not (name.startswith('daemon/app/') or name == 'scripts/android-sdk-root.sh'):
            continue
        if '..' in Path(name).parts:
            raise SystemExit('Invalid source path')
        target = build / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with tree.extractfile(entry) as inp, target.open('xb') as f:
            shutil.copyfileobj(inp, f)
pin = '0b9d8483b7a473653ef08f3b0a2e736ddbe3bf93288f6c90f05800493f798965'
manifest = src/'addons/rootfs-graphics/functional-source/native'/pin
verify(manifest, pin)
for item in json.loads(manifest.read_bytes())['files']:
    name = item['path']
    if name.startswith('daemon/app/') or name == 'scripts/build-daemon-standalone.sh':
        source = src/'nativebundle/source'/name
        verify(source, item['sha256'])
        (build/name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, build/name)
PY
# Generate a one-use test signing identity. No credentials enter the checkout.
bash "$build/scripts/build-daemon-standalone.sh"
cp "$build/daemon/app/build/outputs/apk/debug/app-debug.apk" "$out/daemon.apk"
python3 -I -B - "$out/daemon.apk" <<'PY'
from pathlib import Path
import hashlib, sys
p=Path(sys.argv[1])
print(hashlib.sha256(p.read_bytes()).hexdigest(),p)
PY
