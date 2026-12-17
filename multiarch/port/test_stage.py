#!/usr/bin/env python3
"""Offline integration checks against the actual pinned Xenoid archive."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import cpu
import stage


class SourceStage(unittest.TestCase):
    archive = Path(os.environ.get("XENOID_TEST_ARCHIVE", stage.PROJECT.parent / "daemon-study/upstream.tar.gz"))

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.work = Path(temp.name).resolve()
        cls.root = cls.work / "app"
        cls.tree = cls.root / "upstream"
        cls.info = stage.stage(cls.archive, cls.root)
        cls.env = {
            "PATH": os.environ["PATH"], "HOME": str(cls.work),
            "XENOID_PROJECT": str(cls.tree), "PYTHONDONTWRITEBYTECODE": "1",
        }
        sys.path.insert(0, str(cls.tree / "src"))
        cls.addClassCleanup(sys.path.remove, str(cls.tree / "src"))

    def test_upstream_and_source128(self):
        self.assertEqual(stage.git(self.tree, "rev-parse", "HEAD"), stage.REVISION)
        self.assertEqual(stage.git(self.tree, "write-tree"), stage.GIT_TREE)
        receipt = json.loads((self.root / "port.json").read_bytes())
        self.assertIsNone(self.info["runtimeQualification"])
        self.assertIsNone(receipt["runtimeQualification"])
        manifest = stage.verified(self.root / "source128/nativebundle/manifest.json", stage.SOURCE128)
        stage.verified(self.root / "source128/sdk-manifest.json", stage.SDK)
        rows = json.loads(manifest)["files"]
        self.assertEqual(len(rows), 128)
        for row in rows:
            name = "upstream/" + row["path"]
            change = receipt["changes"].get(name)
            if change:
                self.assertEqual(change["before"]["sha256"], row["sha256"])
            else:
                stage.verified(self.root / name, row["sha256"])
        for name, change in receipt["changes"].items():
            if change["after"] is None:
                self.assertFalse((self.root / name).exists())
            else:
                stage.verified(self.root / name, change["after"]["sha256"])

    def test_archive_and_output_guards(self):
        bad = self.work / "tampered.tar.gz"
        bad.write_bytes(self.archive.read_bytes() + b"x")
        unused = self.work / "unused"
        with self.assertRaisesRegex(ValueError, "source digest mismatch"):
            stage.stage(bad, unused)
        self.assertFalse(unused.exists())
        with self.assertRaisesRegex(ValueError, "new directory"):
            stage.stage(self.archive, self.root)
        self.assertTrue((self.root / "port.json").is_file())

    def test_docker_identity(self):
        from xenoid.runtime_image import RuntimeImageBuilder, RuntimeImageError
        inspect = {
            "Id": cpu.AMD64, "Architecture": "amd64", "Os": "linux",
            "RepoDigests": [cpu.IMAGE],
        }
        builder = object.__new__(RuntimeImageBuilder)
        builder._inspect_image = Mock(return_value=inspect)
        self.assertEqual(builder._resolve_base(cpu.IMAGE).image_id, cpu.AMD64)
        builder._inspect_image.return_value = {**inspect, "Id": "sha256:" + "1" * 64, "RepoDigests": []}
        self.assertEqual(builder._resolve_base("xenoid/runtime:local").reference, "xenoid/runtime:local")
        for key, value in [("Architecture", "arm64"), ("Os", "windows"), ("Id", cpu.ARM), ("RepoDigests", [])]:
            with self.subTest(key=key):
                builder._inspect_image.return_value = {**inspect, key: value}
                with self.assertRaises(RuntimeImageError):
                    builder._resolve_base(cpu.IMAGE)

    def test_native_host_and_oci(self):
        from xenoid.backend import RuntimeManager
        from xenoid.config import InstanceError, new_instance_config
        from xenoid.runtime_image import (
            RuntimeImageError, _require_exact_archive_descriptor, _require_exact_archive_image_config,
        )
        identity = ("phone-2", "28af6155-9834-4c12-920c-54cba6c909a0")
        self.assertEqual(new_instance_config(*identity).backend, "linux-docker")
        for overrides in ({"backend": "colima-docker"}, {"graphics_renderer": "custom"}):
            with self.assertRaises(InstanceError):
                new_instance_config(*identity, overrides)
        manager = object.__new__(RuntimeManager)
        with patch("xenoid.backend.host_info", return_value={"system": "Linux", "machine": "aarch64"}):
            self.assertEqual(manager.ensure_engine_started()["error"], "host_architecture_invalid")
        manager.docker_env = Mock(return_value={})
        manager.docker_base_cmd = Mock(return_value=["docker"])
        with patch("xenoid.backend.which", return_value="docker"), patch("xenoid.backend.run") as run:
            for platform in ["linux/amd64", "linux/arm64", "windows/amd64"]:
                run.return_value = subprocess.CompletedProcess([], 0, stdout=platform + "\n")
                self.assertEqual(manager.engine_reachable(), platform == "linux/amd64")
                run.reset_mock()
                with patch("xenoid.backend.host_info", return_value={"system": "Linux", "machine": "x86_64"}):
                    started = manager.ensure_engine_started()
                run.assert_called_once()
                if platform == "linux/amd64":
                    self.assertEqual(started, {"ok": True, "started": False})
                else:
                    self.assertEqual(started["error"], "engine_architecture_invalid")
        good = {"architecture": "amd64", "os": "linux"}
        self.assertEqual(_require_exact_archive_image_config(good), good)
        for incorrect in [{"os": "linux", "architecture": "arm64"}, {"os": "windows", "architecture": "amd64"}]:
            with self.assertRaises(RuntimeImageError):
                _require_exact_archive_descriptor({"platform": incorrect})
            with self.assertRaises(RuntimeImageError):
                _require_exact_archive_image_config(incorrect)

    def test_runtime_installer_and_storage(self):
        result = json.loads(subprocess.check_output(
            [self.tree / "xenoid", "install-runtime", "--dry-run"], cwd=self.tree, env=self.env,
        ))
        self.assertTrue(result["ok"])
        self.assertIn(cpu.IMAGE, result["stdout"])
        tools = self.work / "fake-tools"
        tools.mkdir()
        stage.write(tools / "uname", b'#!/bin/sh\nif [ "$1" = -s ]; then echo Linux; else echo x86_64; fi\n', 0o755)
        stage.write(tools / "docker", b'''#!/bin/sh
set -eu
case "$1 $2" in
  "context inspect") echo unix:///var/run/docker.sock ;;
  "version --format") echo "$MACHINE" ;;
  "buildx version") echo v0.19.0 ;;
  "pull --platform=linux/amd64") test "$3" = "$IMAGE" ;;
  "image inspect") echo "$INSPECTION" ;;
  "volume inspect") echo /unused ;;
  *) exit 50 ;;
esac
''', 0o755)
        stage.write(tools / "sudo", b"#!/bin/sh\nexit 99\n", 0o755)
        info = {"Id": cpu.AMD64, "Architecture": "amd64", "Os": "linux", "RepoDigests": [cpu.IMAGE]}
        env = dict(self.env, PATH=str(tools) + os.pathsep + self.env["PATH"], MACHINE="linux/amd64",
                   IMAGE=cpu.IMAGE, INSPECTION=json.dumps([info]))
        scripts = self.tree / "scripts"
        installer = scripts / "install-linux-amd64-runtime.sh"
        for candidate in (installer, scripts / "make-rootfs-image.sh", scripts / "redroid-preflight.sh",
                          scripts / "android-sdk-root.sh", scripts / "make-runtime-context.sh",
                          self.tree / "profiles/runtime-v1/scripts/make-runtime-context.sh"):
            subprocess.run(["bash", "-n", candidate], check=True)
        self.assertIn("Verified", subprocess.check_output([installer], env=env, text=True))
        for override in [
            {"DOCKER_HOST": "tcp://example.invalid:2376"},
            {"MACHINE": "linux/arm64"}, {"INSPECTION": json.dumps([{**info, "RepoDigests": []}])},
            {"INSPECTION": json.dumps([{**info, "Architecture": "arm64"}])},
            {"INSPECTION": json.dumps([{**info, "Id": cpu.ARM}])},
        ]:
            wrong = subprocess.run([installer], env={**env, **override}, capture_output=True)
            self.assertNotEqual(wrong.returncode, 0)
        storage = [scripts / "make-rootfs-image.sh", "xenoid/local:tag", "test-volume", "3072",
                   "128000000000", "initialize"]
        wrong = subprocess.run(storage, env={**env, "INSPECTION": "linux/arm64 " + cpu.ARM},
                               capture_output=True, text=True)
        self.assertNotEqual(wrong.returncode, 0)
        self.assertIn("requires a Linux amd64 image", wrong.stderr)

    def test_build_and_deploy_require_x86_64(self):
        from xenoid.artifacts import TARGETS, ArtifactError, _validate_content
        from xenoid.backend import RuntimeManager
        native = [o for t in TARGETS.values() for o in t.outputs if o.elf_machine is not None]
        self.assertTrue(native)
        self.assertEqual({o.elf_machine for o in native}, {"X86_64"})
        self.assertEqual({o.elf_class for o in native}, {64})
        sample = self.work / "elf"
        for machine, bits, order in [(62, 2, "<"), (183, 2, "<"), (62, 1, "<"), (62, 2, ">")]:
            with self.subTest(machine=machine, bits=bits, order=order):
                buf = bytearray(64)
                buf[:6] = b"\x7fELF" + bytes((bits, 1 if order == "<" else 2))
                struct.pack_into(order + "HH", buf, 16, 3, machine)
                sample.write_bytes(buf)
                deploy = RuntimeManager._local_deploy_identity(sample, require_x86_64_elf=True)
                spec = TARGETS["input"].outputs[0]
                if (machine, bits, order) == (62, 2, "<"):
                    _validate_content(sample, spec)
                    self.assertTrue(deploy["ok"])
                    self.assertEqual(deploy["architecture"], "x86_64")
                else:
                    with self.assertRaises(ArtifactError):
                        _validate_content(sample, spec)
                    self.assertFalse(deploy["ok"])

    def test_original_manager_and_cli(self):
        def run(*command):
            return subprocess.check_output(command, cwd=self.tree, env=self.env, text=True)
        manager = self.root / "xenoid-fleet"
        self.assertEqual(run(manager, "--version").strip(), "xenoid-fleet v0.1.54")
        self.assertEqual(json.loads(run(manager, "list", "--json")), {"ok": True, "devices": []})
        prefix = (self.tree / "xenoid", "--instance", "phone-1")
        profile = self.root / "defaults/bluejay-linux-amd64.json"
        result = json.loads(run(*prefix, "init", "--config", profile, "--no-google-services"))
        self.assertTrue(result["ok"])
        config = json.loads(run(*prefix, "config", "show"))["config"]
        self.assertEqual(config["image"], cpu.IMAGE)
        self.assertEqual(config["backend"], "linux-docker")
        self.assertIsNone(config.get("graphics_renderer"))
        self.assertEqual(config["google_services_provider"], "none")
        build = config["cold_profile"]["build"]
        self.assertEqual(build["abi"], "x86_64")
        self.assertEqual(build["abilist"], cpu.ABILIST)
        self.assertEqual(build["abilist64"], cpu.ABILIST)
        self.assertEqual(build["abilist32"], "")
        self.assertEqual(build["dalvik_isa_arm64"], "x86_64")
        # Generate the original create command from the real lease. No
        # privileged container is launched by this offline integration test.
        from xenoid.config import resolve_instance
        from xenoid.backend import RuntimeManager
        with patch.dict(os.environ, self.env, clear=True):
            manager = RuntimeManager(*resolve_instance("phone-1", project_root=self.tree))
            manager.selected_runtime_image = Mock(return_value={
                "derivedTag": "xenoid/local:runtime", "inputSha256": "a" * 64,
                "bootInputSha256": "b" * 64, "baseImageId": cpu.AMD64,
            })
            command = manager.docker_create_command()
        self.assertIn("--platform=linux/amd64", command)
        self.assertIn("--pull=never", command)
        self.assertIn("xenoid/local:runtime", command)
        self.assertIn("androidboot.use_memfd=true", command)
        self.assertIn(f"127.0.0.1:{manager.lease.host_adb_port}:{manager.lease.android_adb_port}", command)
        self.assertIn(f"{manager.lease.volume_name}:/data", command)

    def test_native_example_profiles(self):
        examples = self.tree / "examples"
        manager = json.loads((self.root / "defaults/bluejay-linux-amd64.json").read_bytes())
        self.assertEqual(manager, json.loads((examples / "config-linux-amd64.json").read_bytes()))
        validator = runpy.run_path(str(self.tree / "scripts/import-pixel-template.py"))
        for product in ("bluejay", "raven"):
            path = examples / f"fingerprints/pixel-{product}-android13.json"
            profile = json.loads(path.read_bytes())
            if product == "bluejay":
                self.assertEqual(profile, manager["cold_profile"])
            validated = validator["normalize"](profile, path.name)
            self.assertEqual(validated["build"]["abi"], "x86_64")
            for key, wrong in [("abi", "arm64-v8a"), ("abilist64", "x86_64"), ("dalvik_isa_arm64", "arm64")]:
                modified = {**profile, "build": {**profile["build"], key: wrong}}
                with self.assertRaises(validator["ProfileError"]):
                    validator["normalize"](modified, path.name)

    def test_clean_tree_never_claims_build_success(self):
        report = Path(__file__).with_name("report.py")
        result = subprocess.run([sys.executable, "-IB", report, self.root], capture_output=True,
                                env=self.env, cwd=self.work, text=True, timeout=30)
        self.assertEqual(result.returncode, 1, result.stderr)
        summary = json.loads(result.stdout)
        self.assertFalse(summary["allRecordsVerified"])
        self.assertFalse(summary["runtimeTested"])
        self.assertFalse(summary["verified"])
        self.assertEqual(summary["targets"], 26)
        self.assertEqual(len(summary["unavailable"]), 26)

    def test_default_google_profile(self):
        # Xenoid stores instance state beneath both HOME and XENOID_PROJECT.
        with tempfile.TemporaryDirectory() as home:
            app = Path(home) / "google-enabled"
            stage.stage(self.archive, app)
            project = app / "upstream"
            runtime = [project / "xenoid", "--instance", "phone-24"]
            config = app / "defaults/bluejay-linux-amd64.json"
            env = {**self.env, "HOME": home, "XENOID_PROJECT": str(project)}
            data = subprocess.check_output([*runtime, "init", "--config", config],
                                           cwd=project, env=env)
            result = json.loads(data)
            self.assertTrue(result["ok"])
            self.assertEqual(result["config"]["google_services_provider"], "microg")
            self.assertIsNone(result["config"].get("graphics_renderer"))

    def test_native_toolchain(self):
        script = self.root / "install-toolchain.sh"
        subprocess.run(["bash", "-n", script], check=True)
        body = script.read_text()
        self.assertIn("x86_64-linux-android", body)
        self.assertIn("XENOID_ACCEPT_ANDROID_SDK_LICENSES", body)
        self.assertIn("$ANDROID_HOME/build-tools/35.0.0", body)
        self.assertNotIn("qemu", body.lower())
        self.assertNotIn("aarch64", body)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    SourceStage.archive = parser.parse_args().archive.resolve()
    unittest.main(argv=[sys.argv[0]], verbosity=2)
