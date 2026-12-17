#!/usr/bin/env bash
# Install the original Fleet launcher and its patched Xenoid checkout.
set -euo pipefail
umask 022
src=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
root=$(dirname -- "$src")
prefix=/opt/xenoid-fleet
launcher=/usr/local/bin/xenoid-fleet
revision=c07e56b4aef8cd7e4d56eed11c84781369d29997
image=$(<"$src/image.txt")
archive=
stage_only=
install_only=0
accept=0
check=0
fail() { printf 'Xenoid x86_64: %s\n' "$*" >&2; exit 1; }
usage() {
    cat <<'HELP'
Xenoid Fleet v4 for native Linux x86_64 (development build)
Usage: bash install.sh [--archive FILE] [--stage NEW_DIR]
       sudo -H bash install.sh [--install-only] [--accept-android-licenses]
       sudo -H bash install.sh --check

  --stage NEW_DIR            Extract and patch Xenoid without changing the host.
  --archive FILE             Use a previously downloaded pinned upstream tarball.
  --install-only             Install the host CLI and toolchain without creating a device.
  --accept-android-licenses  Accept SDK terms when provisioning a new toolchain.
  --check                    Run Fleet and Xenoid readiness checks on installed instances.

The x86_64 guest image is under development. The normal create command
requires every original build target and live check to pass.
HELP
}
while (( $# )); do
    case "$1" in
        -h|--help) usage; exit 0 ;;
        --stage|--archive)
            [[ $# -ge 2 && -n "$2" && $2 != -* ]] || fail "Missing value for $1."
            if [[ $1 == --stage ]]; then stage_only=$2; else archive=$2; fi
            shift ;;
        --check) check=1 ;;
        --install-only) install_only=1 ;;
        --accept-android-licenses) accept=1 ;;
        *) fail "Unknown option $1. See --help." ;;
    esac
    shift
done
[[ $(uname -s) == Linux && $(uname -m) =~ ^(x86_64|amd64)$ ]] || fail 'Native Linux x86_64 is required.'
[[ $image =~ ^redroid/redroid@sha256:[0-9a-f]{64}$ ]] || fail 'Bad image pin.'
unset XENOID_EXPECT_INSTANCE_ID XENOID_INSTANCE XENOID_FLEET_UPSTREAM XENOID_PROJECT
export PYTHONDONTWRITEBYTECODE=1
if [[ -n $stage_only ]]; then
    (( !check && !install_only && !accept )) || fail 'Use --stage alone or with --archive.'
elif (( check )); then
    [[ -z $archive && $install_only == 0 && $accept == 0 ]] || fail 'Use --check alone.'
fi
if [[ -z $stage_only ]]; then
    [[ $EUID == 0 && $HOME == /root ]] || fail 'Run with sudo -H.'
    source /etc/os-release
    [[ $ID == ubuntu && $VERSION_ID == 24.04 && $(dpkg --print-architecture) == amd64 ]] || fail 'Use Ubuntu 24.04 amd64.'
    [[ -z ${DOCKER_HOST:-} && -z ${DOCKER_CONTEXT:-} ]] || fail 'Select the local system Docker socket.'
    [[ $(ps -p 1 -o comm=) == systemd && $(getconf PAGESIZE) == 4096 ]] || fail 'Expected systemd and 4 KiB pages.'
fi

check_engine() {
    [[ $(docker context inspect --format '{{.Endpoints.docker.Host}}') =~ ^unix://(/var)?/run/docker.sock$ ]] || fail 'Use local Docker.'
    [[ $(docker info --format '{{.OSType}}/{{.Architecture}}') == linux/x86_64 ]] || fail 'The active Docker engine is not linux/x86_64.'
    [[ $(docker info --format '{{json .DriverStatus}}') == *io.containerd.snapshotter.v1* ]] || fail 'Enable the containerd image store.'
    docker buildx version >/dev/null || fail 'Install Docker Buildx.'
}
image_ready() {
    [[ $(docker image inspect --format '{{.Os}}/{{.Architecture}} {{.Id}}' "$image" 2>/dev/null) == "linux/amd64 ${image#*@}" ]]
}
binder_ready() {
    [[ ! -L /dev/binderfs && -c /dev/binderfs/binder-control &&
       ! -L /dev/binderfs/binder-control && $(findmnt -rn -M /dev/binderfs -o FSTYPE) == binder ]]
}
persist_binder() {
    local name=dev-binderfs.mount unit=/etc/systemd/system/dev-binderfs.mount fragment
    binder_ready || fail 'Expected binderfs and its control device at /dev/binderfs.'
    fragment=$(systemctl show "$name" -p FragmentPath --value)
    if [[ -n $fragment && $fragment != "$unit" ]]; then
        # A vendor unit or an fstab entry already owns this mount.
        echo "Retaining the existing Binder mount definition at $fragment."
        return
    fi
    if [[ -e $unit || -L $unit ]]; then
        [[ -f $unit && ! -L $unit ]] && cmp -s "$src/$name" "$unit" ||
            fail "Existing $unit differs from the Xenoid mount. No changes were made to it."
    else
        systemd-analyze verify "$src/$name"
        install -m 0644 "$src/$name" "$unit"
    fi
    if [[ $fragment != "$unit" || $(systemctl show "$name" -p NeedDaemonReload --value) == yes ]]; then
        systemctl daemon-reload
    fi
    systemctl is-enabled --quiet "$name" || systemctl enable "$name"
    systemctl is-active --quiet "$name" && binder_ready || fail 'Binder mount is unavailable.'
}
if (( check )); then
    [[ -f $prefix/port.json && ! -L $prefix && $(readlink "$launcher") == "$prefix/xenoid-fleet" ]] ||
        fail 'No matching Xenoid amd64 installation.'
    binder_ready || fail 'Binder mount is unavailable.'
    check_engine
    image_ready || fail 'Pinned x86_64 base is unavailable.'
    devices=$("$launcher" list --json)
    python3 -I -c 'import json,sys
report=json.load(sys.stdin)
if report.get("ok") is not True or not report.get("devices"):
    sys.exit("No usable Xenoid instance is registered.")' <<<"$devices"
    "$launcher" run all -- doctor --require-runtime
    exit
fi
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
if [[ -z $stage_only ]]; then
    if [[ -e $launcher || -L $launcher ]]; then
        [[ -L $launcher && $(readlink "$launcher") == "$prefix/xenoid-fleet" ]] || fail 'Existing launcher belongs to another installation.'
    fi
    if [[ -e $prefix || -L $prefix ]]; then
        [[ ! -L $prefix && -f $prefix/port.json && $(stat -c '%u:%g:%a' "$prefix") == 0:0:755 ]] ||
            fail 'Existing installation is unmanaged. Use a clean host or --stage.'
    fi
    exec 9>/run/xenoid-amd64-install.lock
    flock -n 9 || fail 'Another installation is in progress.'
    export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
    apt_ready=0
    packages() {
        local p missing=()
        for p in "$@"; do
            if [[ $(dpkg-query -W -f='${db:Status-Abbrev}' "$p" 2>/dev/null || true) != 'ii ' ]]; then missing+=("$p"); fi
        done
        if (( ${#missing[@]} )); then
            if (( !apt_ready )); then apt-get update; apt_ready=1; fi
            apt-get install -y --no-install-recommends --no-remove "${missing[@]}"
        fi
    }
    packages ca-certificates curl git python3
fi
if [[ -z $archive ]]; then
    archive="$tmp/upstream.tar.gz"
    curl -q --proto '=https' --proto-redir '=https' -fsSL --retry 3 --max-filesize 12000000 \
        "https://codeload.github.com/Umiade/xenoid/tar.gz/$revision" -o "$archive"
fi
stage_source() {
    python3 -E -s -B "$src/port/stage.py" --archive "$archive" --output "$1"
}
if [[ -n $stage_only ]]; then
    stage_source "$stage_only"
    exit
fi

stage_source "$tmp/verified"
(
    cd "$root"
    sha256sum --check --status <<'PINS'
ed6c7dc4299dcf99d2111a59868d7181173efe23a4faa59bdc129d2e99810bd7  qa/manifest.sha256
05bb18f233c17db6286d64707419bc90ebbc29cee3248beb91523019698784a9  install-qa-addon.sh
4b6636148f20b63104c7e7975b3b72911de2f5e42c57f49e415fe978041739b6  control/panel_device_create.py
9994aab4e2aa074a35aac44c2a3da9e11d9aa320d89aba8c4fcace6639a3c444  scripts/upgrade-proxy-control.py
PINS
    sha256sum --check --status qa/manifest.sha256
)
if [[ -e $prefix ]]; then
    cmp -s "$tmp/verified/port.json" "$prefix/port.json" || fail 'Different port revision installed. Keep it intact and use --stage for review.'
    # The installed tree also contains per-host build outputs and cache records.
    python3 -I -B - "$tmp/verified" "$prefix" <<'PY'
from pathlib import Path
import os, stat, sys
source, installed = map(Path, sys.argv[1:])
for parent, dirs, names in os.walk(source):
    if ".git" in dirs:
        dirs.remove(".git")
    for name in names:
        ref = Path(parent) / name
        actual = installed / ref.relative_to(source)
        if (actual.resolve() != actual or not actual.is_file()
                or actual.stat().st_uid or actual.stat().st_mode & 0o022
                or stat.S_IMODE(actual.stat().st_mode) != stat.S_IMODE(ref.stat().st_mode)
                or actual.read_bytes() != ref.read_bytes()):
            raise SystemExit(f"Changed managed file: {actual}")
PY
fi
packages sudo kmod adb e2fsprogs xz-utils build-essential clang llvm libclang-dev libbpf-dev libelf-dev \
    zlib1g-dev libssl-dev pkg-config cmake ninja-build openjdk-17-jdk-headless unzip zip file rsync iptables nodejs udev
kernel=$(uname -r)
[[ -d /lib/modules/$kernel/build ]] || packages "linux-headers-$kernel"
bpftool version >/dev/null 2>&1 || packages "linux-tools-$kernel"
bpftool version >/dev/null
[[ -r /sys/kernel/btf/vmlinux ]] || fail 'Kernel BTF is required by Xenoid.'
for module in binder_linux ip_tables ip6_tables; do
    if ! modinfo "$module" >/dev/null 2>&1 && [[ ! -d /sys/module/$module ]]; then
        packages "linux-modules-extra-$kernel"
    fi
done
modprobe -a ip_tables ip6_tables
[[ -r /proc/net/ip_tables_targets && -r /proc/net/ip6_tables_targets ]] ||
    fail 'Xenoid requires IPv4 and IPv6 kernel netfilter tables.'
printf '%s\n' ip_tables ip6_tables binder_linux | install -m 0644 /dev/stdin /etc/modules-load.d/xenoid-fleet.conf
bash "$tmp/verified/upstream/scripts/setup-linux-binderfs.sh"
persist_binder
command -v docker >/dev/null || packages docker.io docker-buildx
if ! docker buildx version >/dev/null 2>&1; then
    if dpkg-query -W docker-ce >/dev/null 2>&1; then packages docker-buildx-plugin; else packages docker-buildx; fi
fi
if ! systemctl is-enabled --quiet docker.service || ! systemctl is-active --quiet docker.service; then
    systemctl enable --now docker.service
fi
check_engine
if ! image_ready; then
    docker pull --platform linux/amd64 "$image"
    image_ready || fail 'Unexpected image digest or architecture.'
fi
if [[ ! -e $prefix ]]; then
    install -d -m 0755 /opt
    mv -T -- "$tmp/verified" "$prefix"
fi
XENOID_ACCEPT_ANDROID_SDK_LICENSES=$accept bash "$prefix/install-toolchain.sh" "$prefix/toolchain"
install -d -m 0755 /usr/local/bin
if [[ ! -L $launcher ]]; then ln -s "$prefix/xenoid-fleet" "$launcher"; fi
"$launcher" --version
"$prefix/upstream/xenoid" --version
install -d -m 0755 "$prefix/control"
install -m 0644 "$root/control/panel_device_create.py" "$prefix/control/"
install -m 0755 "$root/scripts/upgrade-proxy-control.py" "$prefix/"
# Use the original QA configuration API before the installer snapshots the
# host default. The Intel renderer uses stock ANGLE. Respect prior settings.
if [[ ! -e /etc/xenoid-fleet/qa-graphics.json && ! -L /etc/xenoid-fleet/qa-graphics.json ]]; then
    install -d -o root -g root -m 0700 /etc/xenoid-fleet
    printf '%s\n' '{"renderer_label":null}' | python3 -E -s -B "$root/qa/qa_graphics.py" configure --json-stdin
fi
python3 -E -s -B "$root/qa/qa_graphics.py" show | python3 -I -c '
import json, sys
doc = json.load(sys.stdin)
if doc.get("ok") is not True or doc.get("settings") != {"renderer_label": None}:
    sys.exit("The existing QA renderer is incompatible with native x86_64. Existing settings retained.")
'
# Wait for device initialization without changing the signed-off QA helper.
dropin_dir=/etc/systemd/system/xenoid-qa-zram.service.d
dropin=$dropin_dir/20-xenoid-amd64.conf
[[ ! -L $dropin_dir && ! -L $dropin && ! -L $prefix/prepare-zram.sh ]] ||
    fail 'Unexpected symlink in the zram preparation paths.'
if [[ -e $dropin ]]; then
    cmp -s "$src/20-xenoid-amd64.conf" "$dropin" || fail "An existing $dropin differs from Xenoid."
fi
if [[ -e $prefix/prepare-zram.sh ]]; then
    cmp -s "$src/prepare-zram.sh" "$prefix/prepare-zram.sh" ||
        fail 'Existing zram preparation script differs from Xenoid.'
fi
install -m 0755 "$src/prepare-zram.sh" "$prefix/prepare-zram.sh"
if [[ ! -e $dropin ]]; then
    install -d -m 0755 "$dropin_dir"
    install -m 0644 "$src/20-xenoid-amd64.conf" "$dropin"
    systemctl daemon-reload
fi
# No service reload is necessary on an unchanged installation. In particular,
# a lease can exist before a container has been created. Re-running the full
# QA installer would require a live cgroup binding for that lease. Retain the
# original memory persistence checks around every actual unit installation.
qa_unchanged() {
    local hash rel dst unit
    [[ -f $prefix/.qa-addon-installed && ! -L $prefix/.qa-addon-installed &&
       $(<"$prefix/.qa-addon-installed") == ed6c7dc4299dcf99d2111a59868d7181173efe23a4faa59bdc129d2e99810bd7 ]] || return 1
    while read -r hash rel; do
        case "$rel" in
            qa/*.py|qa/default-bluejay-policy.json) dst="$prefix/panel-scripts/${rel##*/}" ;;
            deploy/xenoid-qa-zram) dst=/usr/local/sbin/xenoid-qa-zram ;;
            deploy/*.service|deploy/*.timer) dst="/etc/systemd/system/${rel##*/}" ;;
            *) continue ;;
        esac
        [[ -f $dst && ! -L $dst && $(stat -c '%u:%g' "$dst") == 0:0 ]] || return 1
        cmp -s "$root/$rel" "$dst" || return 1
    done < "$root/qa/manifest.sha256"
    for dst in /etc/default/xenoid-qa-zram /etc/xenoid-fleet/{qa-resources,device-profile-policy,qa-graphics}.json; do
        [[ -f $dst && ! -L $dst ]] || return 1
    done
    for unit in xenoid-qa-zram.service xenoid-qa-resources.timer xenoid-qa-graphics.timer; do
        systemctl is-enabled --quiet "$unit" && systemctl is-active --quiet "$unit" || return 1
        [[ $(systemctl show -p NeedDaemonReload --value "$unit") == no ]] || return 1
    done
}
if qa_unchanged; then
    echo 'QA sources and active service units are unchanged.'
else
    bash "$root/install-qa-addon.sh"
fi
python3 "$prefix/upgrade-proxy-control.py" --all
if (( install_only )); then
    echo 'Xenoid host tools installed. No guest was created or qualified.'
    exit
fi
"$launcher" capacity --json > "$tmp/capacity.json"
ids=$(python3 -I - "$tmp/capacity.json" <<'PYSELECT'
import json, sys
with open(sys.argv[1]) as f:
    data = json.load(f)
n = data.get("recommended_count")
if data.get("schema") != "dev.xenoid.fleet.capacity/v1" or data.get("ok") is not True or type(n) is not int or n < 1:
    sys.exit("The host has no recommended device capacity.")
if data.get("swap_capacity_ok") is not True:
    sys.exit("Check host swap capacity before creating the fleet.")
print(",".join(map(str, range(1, n + 1))))
PYSELECT
)
"$launcher" create "$ids" --if-missing
"$launcher" run "$ids" -- doctor --require-runtime
