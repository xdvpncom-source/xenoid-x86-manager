#!/usr/bin/env bash
# Dispatch from a checkout. The controller and ARM64 host release share the
# original installer and its pinned assets.
set -euo pipefail

if [[ -z ${BASH_SOURCE[0]:-} || ! -f ${BASH_SOURCE[0]} ]]; then
    echo 'Run sudo -H bash install.sh from a complete xenoid-x86-manager checkout.' >&2
    exit 1
fi
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
if [[ ${1:-} == --controller ]]; then
    exec bash "$root/install-arm64.sh" "$@"
fi
case "$(uname -s)/$(uname -m)" in
    Linux/x86_64|Linux/amd64) exec bash "$root/multiarch/install-amd64.sh" "$@" ;;
    Linux/aarch64|Linux/arm64) exec bash "$root/install-arm64.sh" "$@" ;;
    *)
        echo 'Use Ubuntu 24.04 on a native x86_64 (amd64) or ARM64 (aarch64) Linux host.' >&2
        exit 1 ;;
esac
