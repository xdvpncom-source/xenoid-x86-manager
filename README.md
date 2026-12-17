# Xenoid x86 Manager

**نسخهٔ در حال توسعه** — روی x86_64 نصب ابزارهای میزبان موفق بوده است. ساخت کامل تصویر اندروید و اجرای دستگاه هنوز موفق نشده است. برای استفادهٔ عملی از [نسخهٔ ARM64](README.arm64.md) استفاده کنید.

این شاخه از [نسخهٔ 484e6e0 مدیر اصلی](https://github.com/xdvpncom-source/xenoid-arm64-manager/tree/484e6e0699d12728caad5e06515f5c58fa7ad3e0) شروع شده است. نصب‌کننده روی Linux نوع CPU را تشخیص می‌دهد. مسیر ARM64 همان نصب‌کنندهٔ اصلی است. مسیر x86_64 سورس پین‌شدهٔ Xenoid، پچ‌های v4 و خود مدیر اصلی را آماده می‌کند. مسیر جایگزینی برای اجرای اندروید خام ندارد.

## بررسی سورس روی Linux x86_64

دستورهای زیر در ریشهٔ سورس اجرا می‌شوند. مرحلهٔ اول به Git و Python 3.12 و curl نیاز دارد. پوشهٔ مقصد باید تازه باشد. این مرحله به دسترسی روت نیاز ندارد و سرویس‌های سرور را تغییر نمی‌دهد.

```bash
bash install.sh --stage ../xenoid-checkout
../xenoid-checkout/xenoid-fleet --version
../xenoid-checkout/upstream/xenoid --version
git -C ../xenoid-checkout/upstream rev-parse HEAD
```

خروجی `port.json` شامل نسخهٔ سورس، هش‌های پچ و فهرست تغییرات است. مقدار خالی `runtimeQualification` یعنی تأیید اجرای دستگاه هنوز انجام نشده است. [گزارش آزمون‌ها](multiarch/VERIFICATION.md) محدودیت‌های نسخه را توضیح می‌دهد.

## Development host

Use a dedicated Ubuntu 24.04 amd64 installation with Linux 4 KiB pages, kernel headers, binderfs, BTF, local Docker with the containerd image store, and Buildx. The installer uses systemd, loads kernel modules and installs the original Fleet QA services, including zram. Administrator access is required. Review the [original host instructions](README.arm64.md) before allowing privileged containers. Use an empty server for development. Existing installations and Android data cannot be migrated by this installer.

```bash
sudo -H bash install.sh --help
sudo -H bash install.sh --install-only
sudo -H xenoid-fleet capacity --json
sudo -H xenoid-fleet list
```

The installer prompts before accepting new SDK terms. Pass `--accept-android-licenses` only if you accept those terms. A previously provisioned SDK can also be supplied through `XENOID_ANDROID_SDK_ROOT`. The stage command and the host installer can reuse a tarball via `--archive FILE`. They check its SHA-256, Git tree and commit before applying the source manifests.

The following commands exercise the original build and runtime gates. The current amd64 port is expected to stop before boot. Run these only on a test host. The build report exits nonzero whenever a required target has no valid artifact record. Live acceptance also requires a booted device and the independent Xenoid runtime checks.

```bash
sudo -H xenoid-fleet create 1 --no-google-services --if-missing
sudo -H python3 -IB multiarch/port/report.py
sudo -H python3 -IB multiarch/port/report.py --with-doctor
sudo -H xenoid-fleet run 1 -- doctor --require-runtime
sudo -H bash install.sh --check
```

The host installer checks Binder and both netfilter stacks. It enables [the Binder mount](multiarch/dev-binderfs.mount) before Docker at boot on a fresh machine, leaving existing system mount definitions intact. The optional `--with-doctor` report checks every registered device with the original CLI and omits raw device data. Its top-level `ready` flag requires a complete build and at least one device, with all checks passing on every device. The nested build inventory alone never tests a runtime.

The original installer remains available as [install-arm64.sh](install-arm64.sh), including the explicitly selected controller entry point. The legacy release uses public ARM64 assets and may download them from the original project. Its release archives do not certify the amd64 binaries. This tree includes no private panel, device data, access tokens, SDK archives or locally built APKs.

## Architecture and tests

The target follows [Umiade/xenoid at c07e56b](https://github.com/Umiade/xenoid/tree/c07e56b4aef8cd7e4d56eed11c84781369d29997). The verified parent and successor each describe 128 source files. [The staging code](multiarch/port/stage.py) applies both in order before selecting x86_64 compilers and assets. The copied Fleet launcher calls the original Python CLI. The native Android 13 amd64 base image provides a bridge for compatible ARM64 application libraries. Android system binaries and HALs must still be built for x86_64.

```bash
python3 -B -m unittest discover -s multiarch/tests -v
python3 -B multiarch/bluetooth/test_run.py
python3 -IB multiarch/bluetooth/test_validate_elf.py
python3 -IB multiarch/mesa/test_build.py
curl --proto '=https' --proto-redir '=https' -fsSL --retry 3 \
    https://codeload.github.com/Umiade/xenoid/tar.gz/c07e56b4aef8cd7e4d56eed11c84781369d29997 \
    -o ../xenoid-c07e56b.tar.gz
python3 -B multiarch/port/test_stage.py --archive ../xenoid-c07e56b.tar.gz
bash multiarch/legacy-tests.sh
```

See the [native tools](multiarch/native-core/README.md), [HALs](multiarch/native-hal/README.md), [graphics](multiarch/native-graphics/README.md), [Mesa](multiarch/mesa/README.md), [Bluetooth](multiarch/bluetooth/README.md), [JNI probes](multiarch/smoke/README.md) and [license](LICENSE).
