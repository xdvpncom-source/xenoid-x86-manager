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
python3 -I -B "$runner" patch "$source_root"
python3 -I -B "$runner" graph "$source_root"
```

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
generate just the combined graph. The runner requires an unchanged
Soong graph SHA-256 and a single inclusion of that file. Keep
`combine.log` and the run's `combine-receipt.json` for review.
Stop on any other failure or changed digest. This phase leaves full
Android packaging unresolved.

Continue after verifying the combined graph. The following phases
require the Kati-enabled marker, the original Soong subgraph, and
exactly one complete x86_64 API 33 vendor CFI variant. They never
edit Ninja files or synthesize missing targets.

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

```bash
python3 -I -B multiarch/bluetooth/test_run.py -v
```

**Deployment remains separate.** A passing command check does not establish
binary compatibility or correct runtime behavior. The existing ARM64
qualification receipt applies only to its original image. Before deployment,
qualify the x86_64 ELF pair against the exact AMD64 image and its linker
namespace, verify the full source manifest, typed deleter and imports, and
exercise HCI reset and Bluetooth state transitions on a test device. This
runner never installs the service or contacts a device.
