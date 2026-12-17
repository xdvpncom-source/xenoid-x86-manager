# Linux x86_64 development record

The original Fleet installer and all 128 source files in the release manifest are preserved. The x86_64 staging process applies both the parent and v4 manifests before changing compiler targets, image references, Linux checks, ABI selection and library pins. It publishes these deltas and their hashes in `port.json`. Runtime qualification remains unset. A successful host installation only establishes that the manager and its build environment are present.

## Server checks on 17 December 2026

The test host was an Intel Xeon x86_64 Hetzner CX33 with four vCPUs and 8 GB RAM, Ubuntu 24.04.5, kernel 6.8.0-155-generic, binderfs, Docker Engine 29.1.3, the containerd image store and Buildx 0.30.1. The Linux SDK was provisioned first with the same SDK license already accepted on the development machine. The toolchain then validated JDK 17, Android 35, Build Tools 35.0.0, NDK 27.2.12479018, CMake 3.22.1 and the x86_64 Rust target. The unattended first-install SDK license branch was not exercised.

- Xenoid Fleet v0.1.54 and Xenoid 0.9.3 reported their original versions. The staged upstream Git HEAD matched `c07e56b4aef8cd7e4d56eed11c84781369d29997`. The real CLI pulled and checked the native [amd64 manifest](image.txt).
- Installation included the original QA helpers, two timers and zram service. A repeat host installation detected unchanged QA files and active units. Xenoid registered two Android configurations, one with the Bluejay microG default and one without Google services. Neither represents a running device.
- Reinstallation checked executable modes and IPv4/IPv6 netfilter support. The new Binder mount passed `systemd-analyze verify`. The host reported an active, enabled mount ordered after kernel module loading and before Docker. Reboot recovery and per-device Binder isolation have not been tested.
- Host and prerequisite checks passed. The original CLI accepted `up --dry-run` and selected 26 targets. A full `up` stopped during artifact resolution. [The build report](port/report.py) uses the upstream cache verifier. A separate empty stage produced zero verified entries. It never treats a partial build as a healthy runtime.
- The QA profile must select the native renderer. A custom Mali label is rejected by the x86_64 port. The installer uses the existing QA configuration API on a fresh host and refuses to overwrite an incompatible saved label.
- The distribution copy of apksigner failed the pinned Google APK signer check. Using Android Build Tools 35.0.0 first in PATH allowed the original checks to pass with no changes to the APK or its expected signer. Installing and running Google services inside the final image remains unverified.

## Separate Android component checks

These checks used a clean Android 13 amd64 base image before installing the original manager. The two test containers were removed after the checks, retaining their data volumes. The development installer has no raw Android backend.

- Android reported native ABI x86_64, secondary ABI arm64-v8a and Android API 33. The [JNI probes](smoke/README.md) verified the selected ABI and actual native calculation results from two single-ABI APKs. This only tests the specific libraries used in those APKs.
- Three [core executables](native-core/README.md) passed their argument-path tests. Six input-event and seven simulated loop-control cases passed. Live input routing, filesystem pivot and the native boot sequence still require a managed device.
- Android shell loaded three graphics DSOs and the RIL library and resolved their required symbols. The dynamic linker resolved the AIDL camera, radio and sensor service dependencies. The RIL parser accepted a synthetic valid example and rejected empty and corrupt inputs. The probes did not register HALs or modify system images.
- The standalone Java daemon answered a transport probe. Its aggregate health returned `service_not_ready` without the integrated runtime. Bluetooth crashed in Rootcanal reset on the stock base. A usable x86_64 replacement needs its own build and runtime evidence.

## Building optional components from the original release

The [Bluetooth recipe](bluetooth/README.md) targeted the Android 13 x86_64 vendor CFI service. The original source tool read 319 pinned repositories and 231,233 entries. The checkout had expanded Windows line endings in 59 files outside the selected compile commands. Restoring those files directly from Git allowed the verifier to accept only the three files changed by the original Rootcanal patch.

The 381 bootstrap steps passed. Kati packaging stopped at an unrelated `conscrypt-host` Java rule. A separate invocation of the pinned Soong UI regenerated the combined graph with packaging disabled. The first run regenerated the glob shards. The second returned no work and preserved both graph digests. The build used the earlier development runner and a manual comparison of the two digests. The current automated replay checks have only run against offline fixtures. All 585 host build steps and the four generated install-rule checks passed. The original service from the amd64 base resolved 291 versioned or unversioned strong imports against the pinned direct dependencies in a local image export.

The [Mesa recipe](mesa/README.md) built the linear gralloc module and eleven probes. It passed 29 metadata checks and 113 YUV import checks on the host. The DS source overlay accepted the original YUV patch with zero fuzz. The host LLVM 20.1.6 table generator built successfully. No guest rendering result follows from these checks.

## Remaining work

The build inventory contained 22 verified targets. It lacked `hide`, `overlay`, `zygote` and `profileZygote`. The source includes ARM-only binaries, path assumptions and AArch64 assembly. The four missing records prevent release image creation. These checks are still enforced. Further dependencies include ARM-specific runtime image transforms and the external native proxy engine. The original ARM64 Bluetooth and Mesa archives cannot be used to qualify the Intel image.

No successful full Android boot, `doctor --require-runtime`, end-to-end daemon acceptance, proxy routing, private controller, live multi-device isolation or application compatibility suite is claimed. No physical ARM64 retest or cross-architecture migration was performed.

## Regression tests

The Linux run of [the release suite](legacy-tests.sh) discovered 2,226 cases. 2,182 passed and 44 were skipped by their own prerequisites. This includes 16 native-bundle tests, 2,186 current tests and 24 historical tests that use their own release inputs in a disposable copy. The x86_64 work also passed 11 tests on the original patched source, 21 Bluetooth runner and ELF tests, seven Mesa checkpoint tests and seven dispatcher, reporting and input tests. These are separate from live acceptance.
