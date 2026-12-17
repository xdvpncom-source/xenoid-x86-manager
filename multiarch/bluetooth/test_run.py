"""Offline tests for generated recipes, graph selection and compiler checks."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


spec = importlib.util.spec_from_file_location("bluetooth_build", Path(__file__).with_name("run.py"))
bt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bt)
ROOT = Path("/srv/test-android/source")
VARIANT = "android_vendor.33_x86_64_x86_64_cfi"


def targets(variant):
    directory = ROOT / bt.OUT / bt.MODULE / variant
    return [f"{directory / bt.SERVICE}: strip", f"{directory / 'unstripped' / bt.SERVICE}: linker"]


def partial_graph(root):
    soong = root / bt.OUT / "soong"
    soong.mkdir(parents=True)
    graph = soong / "build.ninja"
    graph.write_text("# test graph\n")
    (soong / ".soong.kati_enabled").touch()
    android = soong / "Android-redroid_x86_64_only.mk"
    installs = soong / "installs-redroid_x86_64_only.mk"
    android.write_text("# Android\n")
    installs.write_text("# installs\n")
    log = root / bt.DIST / "graph.log"
    log.parent.mkdir()
    log.write_text(f"""[100% 381/381] analyzing Android.bp files and generating ninja file at {graph}
FAILED:
{android}: error: conscrypt-host: Installable device module must have LOCAL_SOONG_DEX_JAR set
In file included from {installs}:59904:
In file included from {android}:262944:
build/make/core/soong_java_prebuilt.mk:158: error: done.
03:33:28 ckati failed with: exit status 1
""")
    return graph, log


def commands():
    flags = ["prebuilts/clang/host/linux-x86/clang-r450784d/bin/clang++",
             "--target=x86_64-linux-android33", "-flto=thin", "-fsanitize=cfi",
             "-fsanitize-cfi-cross-dso", "-DROOTCANAL_LMP"]
    def output(module, leaf):
        return "out/soong/.intermediates/" + module + "/" + VARIANT + "/" + leaf
    rows = []
    for module, name in (("libbt-rootcanal", "model/controller/link_layer_controller.cc"),
                         (bt.SERVICE, "bluetooth_hci.cc"), (bt.SERVICE, "service.cc")):
        rows.append({"argv": [*flags, "-c", "test/" + name, "-o", output(module, name + ".o")]})
    rows.append({"argv": [*flags, "-o", output(bt.SERVICE, "unstripped/" + bt.SERVICE)]})
    rows.append({"argv": ["prebuilts/rust/linux-x86/1.59.0/bin/rustc",
                          "--target=x86_64-linux-android", "-o", output("liblmp", "liblmp.a")]})
    return rows


class BluetoothBuild(unittest.TestCase):
    def test_pins_and_generated_shell_syntax(self):
        for name in bt.PINS:
            bt.pinned(bt.DEFAULT_BUNDLE, name)
        for host in (True, False):
            script = bt.recipe(bt.DEFAULT_BUNDLE, ROOT, ROOT / bt.DIST / "host-test", host=host)
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)
            self.assertIn("lunch redroid_x86_64_only-userdebug", script)
            self.assertNotIn("/work/source", script)
            self.assertNotIn("/work/artifacts", script)
            self.assertNotIn("arm64", script)
            if host:
                self.assertIn("installs-redroid_x86_64_only.mk", script)
                self.assertIn("assert stanza in text", script)
                self.assertIn("dupbuild=err", script)
            else:
                self.assertIn("XENOID_BT_VARIANT:?", script)
                self.assertIn(".soong.kati_enabled", script)

    def test_selects_two_real_outputs(self):
        rows = targets("android_vendor.33_arm64_armv8-a_cfi") + targets(VARIANT)
        self.assertEqual(bt.select_variant(rows, ROOT), VARIANT)

    def test_combine_inherits_environment_lunch_and_target(self):
        graph = bt.recipe(bt.DEFAULT_BUNDLE, ROOT, ROOT / bt.DIST, host=False)
        combine = bt.combine_recipe(bt.DEFAULT_BUNDLE, ROOT, ROOT / bt.DIST)
        subprocess.run(["bash", "-n"], input=combine, text=True, check=True)
        prefix = graph.split('if [[ "$PHASE" == graph ]]; then')[0]
        self.assertTrue(combine.startswith(prefix.replace("^(graph|build)$", "^combine$")
                                          .replace("graph|build ABSOLUTE", "combine ABSOLUTE")))
        self.assertIn('TARGETS=(android.hardware.bluetooth@1.1-service.sim)', combine)
        self.assertIn('build/soong/soong_ui.bash --make-mode --skip-kati --skip-ninja '
                      '--skip-soong-tests -j1 "${TARGETS[@]}"', combine)
        self.assertIn('tee "$DIST_DIR/combine.log"', combine)
        self.assertNotIn("graph.log", combine)
        self.assertEqual(combine.count("soong_ui.bash"), 1)

    def test_combine_requires_known_failure_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            graph, log = partial_graph(root)
            original = log.read_text()
            for bad in (original.replace("381/381", "380/381"),
                        original.replace("conscrypt-host", "rootcanal"),
                        original.replace(str(graph), "another.ninja"),
                        original + "FAILED: unrelated\n", original + "extra error: failed\n",
                        original.replace("installs-redroid", "unexpected-redroid"),
                        original.replace("ckati failed", "soong failed")):
                log.write_text(bad)
                with self.assertRaises(ValueError):
                    bt.combine_preflight(root)
            log.write_text(original)
            os.utime(log, (1, 1))
            with self.assertRaisesRegex(ValueError, "predates"):
                bt.combine_preflight(root)

    def test_combine_requires_complete_files_and_no_prior_combined_graph(self):
        for missing in ("soong/build.ninja", "soong/.soong.kati_enabled",
                        "soong/Android-redroid_x86_64_only.mk",
                        "soong/installs-redroid_x86_64_only.mk", "../" + bt.DIST + "/graph.log"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                partial_graph(root)
                (root / bt.OUT / missing).unlink()
                with self.assertRaises(ValueError):
                    bt.combine_preflight(root)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            partial_graph(root)
            for name in ("last_kati_suffix", "combined.ninja"):
                stale = root / bt.OUT / name
                stale.touch()
                with self.assertRaises(ValueError):
                    bt.combine_preflight(root)
                stale.unlink()
                stale.symlink_to("dangling")
                with self.assertRaises(ValueError):
                    bt.combine_preflight(root)
                stale.unlink()

    def test_combine_verifies_original_graph_and_includes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            graph, log = partial_graph(root)
            before = bt.combine_preflight(root)
            combined = root / bt.OUT / "combined.ninja"
            combined.write_text(f"subninja {graph}\ninclude\tbypass.ninja\n")
            with self.assertRaises(ValueError):
                bt.verify_combine(root, before, log.parent)
            combined.write_text(f"subninja {graph}\n")
            bt.verify_combine(root, before, log.parent)
            receipt = json.loads((log.parent / "combine-receipt.json").read_text())
            self.assertEqual(receipt["soong_sha256_before"], receipt["soong_sha256_after"])
            graph.write_text("# changed graph\n")
            with self.assertRaisesRegex(ValueError, "graph changed"):
                bt.verify_combine(root, before, log.parent)

    def test_mismatch_and_ambiguity_stop_selection(self):
        for bad in ([], targets(VARIANT)[1:], targets(VARIANT[:-4]),
                    targets("android_vendor.33_x86_64_cfi_disabled"),
                    targets("android_vendor.34_x86_64_cfi"),
                    targets("android_vendor.33_native_bridge_arm64_armv8-a_cfi"),
                    targets(VARIANT) + targets("android_vendor.33_x86_64_cfi")):
            with self.assertRaises(ValueError):
                bt.select_variant(bad, ROOT)

    def test_rejects_modified_combined_graph(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            out = root / bt.OUT
            (out / "soong").mkdir(parents=True)
            (out / "soong/.soong.kati_enabled").touch()
            soong = out / "soong/build.ninja"
            soong.write_text("# test graph\n")
            graph = out / "combined.ninja"
            graph.write_text(f"subninja {soong}\n")
            bt.check_graph(root)
            graph.write_text(f"subninja {soong}\ninclude replacement.ninja\n")
            with self.assertRaises(ValueError):
                bt.check_graph(root)

    def test_command_evidence_retains_all_fatal_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "policy.py")
            script.write_text(bt.command_policy(bt.DEFAULT_BUNDLE))
            data = Path(tmp, "input.json")
            def validate(rows):
                data.write_text(json.dumps({"origin": "expanded_target_ninja_commands", "commands": rows}))
                return subprocess.run([sys.executable, "-I", "-B", script, data], capture_output=True)
            clean = validate(commands())
            self.assertEqual(clean.returncode, 0, clean.stderr)
            self.assertEqual(len(json.loads(clean.stdout)["required_commands"]), 5)
            for flag in ("-flto=thin", "-fsanitize=cfi", "-fsanitize-cfi-cross-dso",
                         "-DROOTCANAL_LMP", "--target=x86_64-linux-android33"):
                altered = commands()
                altered[0]["argv"].remove(flag)
                self.assertNotEqual(validate(altered).returncode, 0)
            for flag in ("-fno-sanitize=cfi", "-fsanitize-recover=cfi", "-UROOTCANAL_LMP"):
                altered = commands()
                altered[0]["argv"].append(flag)
                self.assertNotEqual(validate(altered).returncode, 0)
            self.assertNotEqual(validate(commands()[:-1]).returncode, 0)


if __name__ == "__main__":
    unittest.main()
