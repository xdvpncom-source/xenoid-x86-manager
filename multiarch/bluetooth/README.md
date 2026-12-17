# Android 13 x86_64 Bluetooth service build

This runner adapts the [reviewed Rootcanal build](../../nativebundle/bluetooth/BUILD.md)
to `redroid_x86_64_only-userdebug`. It keeps the original source plan,
CFI ownership patch, generated installation checks and compiler flags.
Use a Linux x86_64 AOSP builder with at least 12 GiB available memory
and sufficient storage for the pinned source checkout, graph and build.
The host running Android does not need to be the builder.

Start with a completed checkout from the existing
[`checkout_selected.py`](../../nativebundle/bluetooth/build/checkout_selected.py).
The runner reads its ownership marker, checks all 319 exact project revisions
and verifies the pinned scripts. Only the `patch` phase calls the original
patch tool with `--apply`. The output tree is `out-bluetooth-r74-x86_64`;
logs and per-run evidence go into `dist-bluetooth-r74-x86_64`.

Run each phase from the Fleet repository root. Set `source_root` to the
absolute checkout path. To run a separately copied script, pass
`--bundle /path/to/nativebundle/bluetooth` before the phase.

```bash
source_root=/srv/xenoid-build/android/source
runner=multiarch/bluetooth/run.py
python3 -IB multiarch/bluetooth/checkout_bytes.py "$source_root"
python3 -IB multiarch/bluetooth/checkout_bytes.py --apply "$source_root"
python3 -I -B "$runner" patch "$source_root"
python3 -I -B "$runner" graph "$source_root"
```

The first command lists Windows-only project files that Git automatically
expanded to CRLF. On the owned checkout, the second restores their exact
LF bytes from the pinned Git commits in jsoncpp, lz4 and zstd. The helper
refuses any other content change. The original source verifier still
checks the entire tree against Git objects and the three-file patch.

Inspect `dist-bluetooth-r74-x86_64/graph.log` before continuing.
When Soong completes all 381 steps, Kati can stop during unrelated Java
packaging with `conscrypt-host: Installable device module must have
LOCAL_SOONG_DEX_JAR set`. If this is the only failure and the combined
graph is missing, run the following phase explicitly.

```bash
python3 -I -B "$runner" combine "$source_root"
```

`combine` checks the fresh graph log for that specific Kati error and
include trace, the product's two generated makefiles, the Soong graph
and Kati-enabled marker. It stops if `last_kati_suffix` or
`combined.ninja` already exists. The pinned Soong UI uses the same
environment, product and service target with
`--make-mode --skip-kati --skip-ninja --skip-soong-tests -j1` to
generate the combined graph. The runner verifies that its only inclusion
is the original Soong graph. Full Android packaging remains unresolved.

On the first invocation Soong can regenerate all 1,024 glob shards and
rewrite `soong/build.ninja`. A changed SHA-256 fails the first pass.
Inspect the printed evidence directory's `combine.log` and
`combine-receipt.json`. Only a successful UI command with the complete
1,025-step regeneration and a receipt marked `failed_regeneration`
qualifies for one explicit repeat in the same shell environment.

```bash
python3 -I -B "$runner" recombine "$source_root"
```

`recombine` checks the first receipt, log, script, environment and both
graph digests. It invokes the identical Soong command and requires
`ninja: no work to do.` with both graph SHA-256 values unchanged.
Any further change, missing evidence, unexpected work or failed UI
command stops the build. A successful first pass needs no repeat.

Keep the `combine.json` and, if used, `recombine.json` requests under
`dist-bluetooth-r74-x86_64` and both referenced evidence directories.
Each attempt has its own script, log and receipt with full before/after
hashes. The initial combined graph has no prior hash because it does
not yet exist. The second receipt links back to the failed first pass
through its request. The runner never overwrites the first record.

Continue after a verified first pass or repeat. The following phases
require recorded graph hashes from this runner, the Kati-enabled marker,
the original Soong subgraph, and exactly one complete x86_64 API 33
vendor CFI variant. They never edit Ninja files or synthesize missing
targets.

```bash
python3 -I -B "$runner" select "$source_root"
python3 -I -B "$runner" host "$source_root"
python3 -I -B "$runner" build "$source_root"
python3 -I -B "$runner" commands "$source_root"
```

`select` prints the actual stripped and unstripped targets from Ninja.
`host` builds compiler prerequisites and checks their generated Kati
install rules. `build` requires a strict dry run and requests retention
of response files. `commands` captures the selected targets' real Ninja
commands, expands response files and checks the X86 Android toolchains,
fatal CFI, cross-DSO CFI, LTO and shared `ROOTCANAL_LMP` layout. It fails
on unavailable evidence. The offline unit tests use synthetic graph rows
and compiler arguments.

## Offline ELF checks

Use the two output paths from `selection.json` in order. Set
`commands_dir` to the evidence directory printed by `commands`.
GNU binutils provides `readelf`, `nm` and `objdump`. To use LLVM,
pass the three corresponding executable paths with `--readelf`,
`--nm` and `--objdump`.

```bash
python3 -I -B multiarch/bluetooth/validate_elf.py \
  --service "$stripped" --unstripped "$full" --commands-dir "$commands_dir"
```

The JSON report covers ELF64 x86_64 PIE, the Android interpreter,
Bluetooth HIDL dependencies, matching load segments and build IDs,
the CFI entry and versioned slowpath, and a direct call or tail jump
from the typed C++ deleter to the defined `link_manager_destroy` address.
Neither executable runs. With `--commands-dir` the validator also checks
the selected paths and repeats the pinned command policy. For a copied
ELF pair omit that option. The report then leaves `target_commands`
null. Matching paths alone cannot prove which sources produced an ELF.

For optional source verification use the manifest created outside the
checkout by the original `build/source_tree.py create` and its independently
recorded SHA-256. Supply all four evidence options together.

```bash
bundle=nativebundle/bluetooth
manifest="$(dirname "$source_root")/source-manifest.json"
python3 -IB "$bundle/build/source_tree.py" create --root "$source_root" \
  --plan "$bundle/build/source-plan.json" --approved-patch "$bundle/patch-manifest.json" \
  --output "$manifest"
manifest_sha256=$(sha256sum "$manifest" | cut -d' ' -f1)
```

Use the source verifier on a fresh unpacking of the Git-free payload.
Some pinned projects contain only an empty Git repository. The strict
archive verifier rejects extra directories in the original checkout,
including `device/generic/qemu` when its tree is empty. The pinned
packing tool verifies the manifest against the checkout and rechecks
each file as it streams the bytes. Keep the original checkout for
the commands and both ELF paths. Allow at least 11 GiB for the payload.

```bash
set -o pipefail
payload=$(mktemp -d)
python3 -IB "$bundle/build/source_tree.py" pack --root "$source_root" \
  --manifest "$manifest" --manifest-sha256 "$manifest_sha256" |
  tar --no-same-owner --same-permissions -xf - -C "$payload"
python3 -IB "$bundle/build/source_tree.py" verify --root "$payload" \
  --manifest "$manifest" --manifest-sha256 "$manifest_sha256"
python3 -I -B multiarch/bluetooth/validate_elf.py \
  --service "$stripped" --unstripped "$full" --commands-dir "$commands_dir" \
  --source-root "$payload" --source-manifest "$manifest" \
  --manifest-sha256 "$manifest_sha256"
```

The validator checks the pinned plan, all 319 project identities and the
approved patch manifest. It runs the original `validate_source` on the
checkout and verifies the sanitizer ignorelists from the command evidence
against the attested files. The `source` report is null when skipped.
Ignorelist policy still needs review. No runtime or linker checks run.

## Check direct imports against the pinned base

The following step reads an export of the original amd64 image. It never
starts Android. It verifies the baseline service and 21 library files
against [the pinned hashes](base-deps.json), then checks the exact dynamic
contract and strong imports with symbol versions. For each of the 13 direct
dependencies, only exports common to all its pinned candidates count.
The vendor, system, VNDK and runtime directories are considered. Transitive
dependencies and runtime linker namespace selection remain live test items.

```bash
(
  set -eu
  root=$(mktemp -d)
  container=$(docker create --platform linux/amd64 --pull=never --network none "$(cat multiarch/image.txt)")
  trap 'docker rm -v "$container" >/dev/null; rm -f "$root/image.tar"; rmdir "$root"' EXIT
  docker export "$container" -o "$root/image.tar"
  python3 -IB multiarch/bluetooth/check_imports.py --rootfs "$root/image.tar"
  python3 -IB multiarch/bluetooth/check_imports.py --rootfs "$root/image.tar" --service "$stripped"
)
```

## Offline tests

```bash
python3 -I -B multiarch/bluetooth/test_run.py -v
python3 -I -B multiarch/bluetooth/test_validate_elf.py -v
```

**Deployment remains separate.** A passing command check does not establish
binary compatibility or correct runtime behavior. The existing ARM64
qualification receipt applies only to its original image. Before deployment,
qualify the x86_64 ELF pair against the exact AMD64 image and its linker
namespace, verify the full source manifest, typed deleter and imports, and
exercise HCI reset and Bluetooth state transitions on a test device. This
runner never installs the service or contacts a device.
