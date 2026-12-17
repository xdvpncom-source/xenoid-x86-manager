import json
from pathlib import Path
import runpy
import subprocess
import unittest
from unittest.mock import patch


report = runpy.run_path(str(Path(__file__).resolve().parents[1] / "port/report.py"))


def fixture(name):
    return {"schema": "dev.xenoid.doctor/v1", "instance": {"instanceName": name},
            "ok": True, "complete": True, "runtimeAvailable": True, "runtimeRequired": True,
            "checks": [dict(name=field, ok=True) for field in sorted(report["REQUIRED"])]}


class ReportTests(unittest.TestCase):
    def test_summary_redacts_details(self):
        status = fixture("phone-1")
        status["sections"] = {"untrusted": "raw_details"}
        status["checks"][0].update(reason="raw_details", config="raw_details", skipped=True)
        doc, ready = report["summary"](status, "phone-1")
        self.assertFalse(ready)
        self.assertNotIn("raw_details", json.dumps(doc))
        self.assertTrue(doc["checks"][0]["skipped"])

    def test_missing_and_untrusted_checks(self):
        for action in ("drop", "duplicate", "mismatch", "not-required"):
            status = fixture("phone-1")
            if action == "drop":
                status["checks"].pop()
            elif action == "duplicate":
                status["checks"].append(status["checks"][0])
            elif action == "mismatch":
                status["instance"]["instanceName"] = "phone-2"
            else:
                status["runtimeRequired"] = False
            with self.subTest(action=action), self.assertRaises(ValueError):
                report["summary"](status, "phone-1")

    def test_every_registered_device_is_required(self):
        def result(doc, code=0):
            return subprocess.CompletedProcess([], code, json.dumps(doc).encode())
        for count, failed, expected in ((0, 0, False), (2, 1, False), (2, 0, True)):
            devices = [{"id": n, "instanceName": f"phone-{n}", "ok": True} for n in range(1, count + 1)]
            answers = [result({"ok": True, "devices": devices})]
            answers.extend(result(fixture(d["instanceName"]), int(d["id"] == failed)) for d in devices)
            with self.subTest(count=count, failed=failed), patch("subprocess.run", side_effect=answers) as run:
                checks, ready = report["doctor"](Path("/opt/xenoid-fleet"))
                self.assertEqual(len(checks), count)
                self.assertEqual(run.call_count, count + 1)
                self.assertIs(ready, expected)
