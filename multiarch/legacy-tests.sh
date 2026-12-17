#!/usr/bin/env bash
# The ARM64 release tests compare its generated entry point byte for byte.
# Restore its original filename in an isolated copy of the current checkout.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
stage=$(mktemp -d "${TMPDIR:-/tmp}/xenoid-arm64-tests.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
export PYTHONDONTWRITEBYTECODE=1 COPYFILE_DISABLE=1
tar -C "$root" --exclude=.git --exclude=multiarch --exclude=__pycache__ --exclude='*.pyc' -cf - . |
    tar -C "$stage" -xf -
cd "$stage"
mv -f install-arm64.sh install.sh
for script in install.sh install-qa-addon.sh install-toolchain.sh deploy/xenoid-qa-zram native/xenoid-hwcomposer/build.sh; do
    bash -n "$script"
done
sha256sum --check qa/manifest.sha256
python3 tests/verify_release.py
python3 -m unittest discover -s nativebundle/tests -v

# These tests reconstruct an older controller and its DS installer. Their
# immutable inputs predate the current QA updates and the Mesa YUV handoff.
# Run every other discovered test against the current files first.
historical=(
    test_functional_successor_controller.Tests
    test_functional_successor_normal.Tests
    test_functional_default_install.Tests.test_entry_chain_is_pinned_before_execution_and_shell_syntax_valid
    test_functional_default_install.Tests.test_stdin_normal_entry_uses_pinned_fallback_without_unbound_source_or_network
    test_normal_controller_distribution.Tests.test_main_gate_is_exact_both_current_entry_pins
    test_normal_controller_distribution.Tests.test_actual_main_and_stdin_controller_help_dispatch_without_host_or_network
)
python3 - "${historical[@]}" <<'PY'
import sys, unittest

def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item

suite = list(cases(unittest.defaultTestLoader.discover("tests")))
frozen = list(cases(unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:])))
selected = {case.id() for case in frozen}
current = [case for case in suite if case.id() not in selected]
if not frozen or len(suite) != len(current) + len(frozen):
    raise SystemExit("Unexpected historical test selection")
print(f"Running {len(current)} current tests and {len(frozen)} frozen release tests", flush=True)
result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(current))
sys.exit(not result.wasSuccessful())
PY

# Offline fixture from xdvpncom-source/xenoid-arm64-manager. The four QA
# inputs are from rootfs-graphics-addon-v4 (0ba6773b45c354aabd31327af826f3673a5c0206).
# The dispatcher is from rootfs-graphics-cpu-vulkan-ds (7388bc8ae01e29cbf1ecbbe5d5cc99e7e7e0845d).
# Only this disposable tree is changed. Existing pins remain authoritative.
git apply --whitespace=nowarn tests/fixtures/arm64-v4-controller.patch
printf '%s  install.sh\n' a0019dbbd730ee2a9fa56c43e589d27e0844a44d900fbfaa0531cd06bb456289 | sha256sum --check -
PYTHONPATH="$stage/tests" python3 -m unittest -v "${historical[@]}"
