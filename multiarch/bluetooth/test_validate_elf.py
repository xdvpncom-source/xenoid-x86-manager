"""Offline parser tests. Fixtures are synthetic and never executed as binaries."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest


def sibling(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


elf = sibling("validate_elf")
DYNAMIC = ("0x6ffffffb (FLAGS_1) Flags: NOW PIE\n" +
           "".join(f"0x1 (NEEDED) Shared library: [{lib}]\n" for lib in sorted(elf.REQUIRED_LIBS)))
SYMBOLS = """4: 0000000000000000 0 FUNC GLOBAL DEFAULT UND __cfi_slowpath@LIBC_OMR1 (3)
5: 0000000000003000 74 FUNC GLOBAL DEFAULT 13 __cfi_check
"""


def header_fixture():
    data = bytearray(256)
    data[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HHIQQQIHHHHHH", data, 16, 3, 62, 1, 0x1000, 64, 0, 0, 64, 56, 2, 0, 0, 0)
    struct.pack_into("<IIQQQQQQ", data, 64, 1, 5, 0, 0x1000, 0, len(data), len(data), 0x1000)
    interp = b"/system/bin/linker64\0"
    struct.pack_into("<IIQQQQQQ", data, 120, 3, 4, 176, 0, 0, len(interp), len(interp), 1)
    data[176:176 + len(interp)] = interp
    return data


class ElfChecks(unittest.TestCase):
    def test_load_segments_normalize_section_coordinates_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data"
            data = header_fixture()
            path.write_bytes(data)
            stripped = dict(elf.image(path), build_id="ab", needed=[], symtab=False, debug_info=False)
            struct.pack_into("<Q", data, 40, 256)
            struct.pack_into("<HHH", data, 58, 64, 2, 1)
            path.write_bytes(data + bytes(128))
            full = dict(elf.image(path), build_id="ab", needed=[], symtab=True, debug_info=True)
            elf.check_pair(stripped, full)
            for change in ({"build_id": "cd"}, {"needed": ["other"]}, {"symtab": False}):
                with self.assertRaises(ValueError):
                    elf.check_pair(stripped, {**full, **change})
            data[220] ^= 1
            path.write_bytes(data + bytes(128))
            with self.assertRaisesRegex(ValueError, "segments"):
                elf.check_pair(stripped, {**full, **elf.image(path)})

    def test_rejects_arm_bad_headers_interpreter_and_executable_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data"
            for offset, value in ((18, 183), (54, 55), (68, 7), (176, 33), (4, 1)):
                data = header_fixture()
                data[offset] = value
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    elf.image(path)
            path.write_bytes(header_fixture()[:120])
            with self.assertRaises(ValueError):
                elf.image(path)

    def test_requires_hidl_pie_and_both_cfi_symbols(self):
        self.assertEqual(set(elf.dynamic_checks(DYNAMIC, SYMBOLS)), elf.REQUIRED_LIBS)
        for dynamic in (DYNAMIC.replace("PIE", ""), DYNAMIC + "0 (RPATH) [lib]\n",
                        DYNAMIC.replace("libhidlbase.so", "other.so")):
            with self.assertRaises(ValueError):
                elf.dynamic_checks(dynamic, SYMBOLS)
        for missing in ("__cfi_check", "__cfi_slowpath", "LIBC_OMR1", "GLOBAL"):
            with self.assertRaises(ValueError):
                elf.dynamic_checks(DYNAMIC, SYMBOLS.replace(missing, "other"))

    def test_typed_deleter_requires_direct_branch_to_real_symbol_address(self):
        name = elf.DELETER + ".cfi"
        table = f"3000 t {elf.DELETER}\n3010 t {name}\n1200 t link_manager_destroy\n"
        values = elf.deleter_symbols(table)
        self.assertEqual(values, (name, 0x3010, 0x1200))
        label = f"00003010 <{name}>:\n    3010:  "
        for branch in ("jmp 1200", "callq 0x1200"):
            elf.check_branch(label + branch + " <link_manager_destroy>\n", *values)
        for bad in ("jmp *%rax", "call 1234 <link_manager_destroy>",
                    "jmp 1200 <link_manager_destroy@plt>",
                    "call 1200 <link_manager_destroy>\n3014: jmpq *%rax"):
            with self.assertRaises(ValueError):
                elf.check_branch(label + bad, *values)
        for bad in (table + table, table.replace("PK11LinkManager", "Pv"),
                    table.replace("link_manager_destroy", "other")):
            with self.assertRaises(ValueError):
                elf.deleter_symbols(bad)

    def test_commands_bind_exact_paths_and_recheck_flags(self):
        fixtures = sibling("test_run")
        with tempfile.TemporaryDirectory() as tmp:
            evidence = Path(tmp).resolve()
            service = fixtures.ROOT / fixtures.bt.OUT / fixtures.bt.MODULE / fixtures.VARIANT / fixtures.bt.SERVICE
            full = service.parent / "unstripped" / fixtures.bt.SERVICE
            rows = fixtures.commands()
            rows[3]["argv"][-1] = str(full)
            (evidence / "selection.json").write_text(json.dumps({
                "variant": fixtures.VARIANT, "outputs": [str(service), str(full)]}))
            raw = evidence / "commands.txt"
            raw.write_text("synthetic command evidence\n")
            commands = evidence / "commands.json"
            data = {"origin": "expanded_target_ninja_commands", "commands": rows, "input_sha256": elf.sha(raw)}
            commands.write_text(json.dumps(data))
            checks = elf.run(elf.sys.executable, "-I", "-B", "-c",
                             fixtures.bt.command_policy(fixtures.bt.DEFAULT_BUNDLE), commands)
            (evidence / "command-checks.json").write_text(checks)
            report = elf.command_checks(evidence, None, service, full)
            self.assertEqual(report["variant"], fixtures.VARIANT)
            with self.assertRaises(ValueError):
                elf.command_checks(evidence, None, service, full.with_name("other"))
            rows[0]["argv"].append("-fno-sanitize=cfi")
            commands.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                elf.command_checks(evidence, None, service, full)
            raw.write_text("changed\n")
            with self.assertRaisesRegex(ValueError, "evidence changed"):
                elf.command_checks(evidence, None, service, full)

    def test_source_options_must_be_complete(self):
        opts = dict(source_root=Path("/source"), source_manifest=Path("/manifest"),
                    manifest_sha256="b" * 64, commands_dir=Path("/commands"))
        self.assertTrue(elf.source_requested(SimpleNamespace(**opts)))
        self.assertFalse(elf.source_requested(SimpleNamespace(**dict.fromkeys(opts))))
        for key in opts:
            with self.assertRaisesRegex(ValueError, "Source validation requires"):
                elf.source_requested(SimpleNamespace(**{**opts, key: None}))
        with self.assertRaisesRegex(ValueError, "Invalid manifest"):
            elf.source_requested(SimpleNamespace(**{**opts, "manifest_sha256": "abc"}))

    def test_original_source_validator_rejects_unattested_ignorelist(self):
        bt, bundle = elf.build_helpers(None)
        plan = json.loads(bt.pinned(bundle, "build/source-plan.json"))
        patch = json.loads(bt.pinned(bundle, "patch-manifest.json"))
        heads = [{key: row[key] for key in ("path", "commit", "url")} for row in plan["projects"]]
        # A partial inventory can reach the ignorelist check but cannot pass source verification.
        entries = [{"path": "packages/modules/Bluetooth/" + name, "sha256": record["after_sha256"]}
                   for name, record in sorted(patch["files"].items())]
        canonical = json.dumps(entries, sort_keys=True, separators=(",", ":")) + "\n"
        manifest = {"schema": "xenoid.source-tree-attestation/v1", "source_heads": heads,
                    "source_plan_sha256": bt.PINS["build/source-plan.json"],
                    "approved_patch_manifest_sha256": bt.PINS["patch-manifest.json"],
                    "approved_patch_sha256": patch["patch_sha256"], "entries": entries,
                    "approved_modified_paths": [entry["path"] for entry in entries],
                    "tree_sha256": elf.hashlib.sha256(canonical.encode()).hexdigest()}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ignore = root / "cfi_blocklist.txt"
            ignore.write_text("test\n")
            source = root / "manifest.json"
            source.write_text(json.dumps(manifest))
            args = SimpleNamespace(bundle=bundle, source_manifest=source,
                                   manifest_sha256=elf.sha(source), source_root=root)
            commands = {"checks": {"ignorelist_paths": [ignore.name]}}
            with self.assertRaisesRegex(ValueError, "unattested sanitizer ignorelist"):
                elf.source_checks(args, commands)
            heads.pop()
            source.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                elf.source_checks(args, commands)
            args.manifest_sha256 = elf.sha(source)
            with self.assertRaisesRegex(ValueError, "319-project"):
                elf.source_checks(args, commands)


if __name__ == "__main__":
    unittest.main()
