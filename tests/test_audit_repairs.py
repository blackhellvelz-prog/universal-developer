"""Regression cases for the independent v1.0.0 audit."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class AuditRepairs(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.environ.get("UD_TEST_ROOT"), prefix="ud-audit-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.memory = self.root / ".universal-developer"
        self.ud("init", "--name", "Audit regression")

    def ud(self, *args, code=0, raw=False):
        launcher = [os.environ["UD_AUDIT_PYZ"]] if os.environ.get("UD_AUDIT_PYZ") else ["-m", "ud"]
        result = subprocess.run([sys.executable, "-B", *launcher, "--project", str(self.root), *map(str, args)],
                                cwd=Path(__file__).resolve().parents[1], capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout if raw or code else json.loads(result.stdout)

    def task(self, identifier, *options, criterion="Criterion for the audit"):
        return self.ud("tasks", "add", identifier, "--title", f"Audit task {identifier}",
                       "--criterion", criterion, *options)

    def rule(self, identifier, text, *options):
        return self.ud("requirements", "add", identifier, "--classification", "mandatory", "--status",
                       "active", "--source", "Audit test regression", "--text", text, *options)

    def test_a01_budget_priority_and_explicit_incompleteness(self):
        self.rule("FIRST", "Keep the existing public output stable.")
        self.task("GO", criterion="Long acceptance criterion " + "я" * 530)
        small = self.ud("context", "--task", "GO", "--budget", 512, raw=True)
        self.assertIn("Keep the existing public output stable.", small)
        self.assertIn("Incomplete context", small)
        self.assertIn("ud requirements list", small)
        self.assertLessEqual(len(small.rstrip("\n")), 512)
        ordinary = self.ud("resume", "--task", "GO", raw=True)
        self.assertIn("Long acceptance criterion", ordinary)
        self.assertNotIn("Incomplete context", ordinary)
        for count in range(24):
            self.rule(f"REQ-{count:02}", f"Check {count} " + "о" * 240)
        crowded = self.ud("context", "--task", "GO", "--budget", 2000, raw=True)
        self.assertIn("FIRST [mandatory]", crowded)
        self.assertIn("Incomplete context", crowded)
        self.assertIn(".universal-developer/records/", crowded)
        self.assertLessEqual(len(crowded.rstrip("\n")), 2000)
        expanded = self.ud("context", "--task", "GO", "--budget", 12000, raw=True)
        self.assertIn("REQ-23 [mandatory]", expanded)
        self.assertNotIn("Incomplete context", expanded)

    def test_a02_retired_and_superseded_decisions(self):
        for identifier in ("RETIRED", "SUPERSEDED", "ACTIVE", "PROPOSAL"):
            self.ud("decisions", "add", identifier, "--status", "proposed" if identifier == "PROPOSAL" else
                    "active", "--source", "Audit", "--text", f"Magenta {identifier} former value")
        self.task("GO", "--decision", "RETIRED", "--decision", "SUPERSEDED", "--decision", "ACTIVE",
                  "--decision", "PROPOSAL")
        self.assertIn("RETIRED", {hit["id"] for hit in self.ud("search", "magenta", "--mode", "fts")})
        self.ud("decisions", "retire", "RETIRED")
        old = self.memory / "records/decisions/SUPERSEDED.json"
        row = json.loads(old.read_text(encoding="utf-8"))
        row["status"] = "superseded"
        old.write_text(json.dumps(row), encoding="utf-8")
        active = self.ud("context", "--task", "GO", raw=True)
        self.assertIn("Magenta ACTIVE", active)
        self.assertNotIn("Magenta RETIRED", active)
        self.assertNotIn("Magenta SUPERSEDED", active)
        self.assertNotIn("Magenta PROPOSAL", active)
        for mode in ("base", "fts", "fuzzy"):
            self.assertEqual({hit["id"] for hit in self.ud("search", "magenta", "--mode", mode)}, {"ACTIVE"})
        history = {hit["id"]: hit["status"] for hit in self.ud("search", "magenta", "--history")}
        self.assertEqual(history, {"ACTIVE": "active", "RETIRED": "retired", "SUPERSEDED": "superseded"})
        historical = self.ud("context", "--task", "GO", "--query", "magenta", "--level", 3, raw=True)
        self.assertIn("RETIRED [retired, historical]", historical)
        self.assertIn("SUPERSEDED [superseded, historical]", historical)
        self.assertNotIn("Magenta PROPOSAL", historical)

    def test_a03_search_and_surface_failure_only_for_current_task(self):
        self.task("GO")
        self.task("OTHER")
        self.ud("attempt", "GO", "optimistic-load", "--reason", "Duplicated replay overwrote the lock.")
        self.ud("attempt", "OTHER", "wrong-root", "--reason", "Filesystem path belonged to another task.")
        self.ud("attempt", "GO", "optimistic-load", "--reason", "Reset after review.", "--severity", "reset")
        hits = self.ud("search", "optimistic replay", "--history")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["task"], "GO")
        self.assertEqual(hits[0]["strategy"], "optimistic-load")
        self.assertIn("overwrote the lock", hits[0]["text"])
        self.assertEqual(self.ud("search", "replay"), [])
        context = self.ud("context", "--task", "GO", "--level", 3, "--query", "belonged replay", raw=True)
        self.assertIn("Known failure for GO", context)
        self.assertIn("overwrote the lock", context)
        self.assertNotIn("belonged to another task", context)

    def test_a04_fallback_from_missing_marker_and_damaged_newest_blob(self):
        first = self.ud("checkpoint")["id"]
        self.ud("update", "STATUS.md", "--text", "Changed after first snapshot")
        second = self.ud("checkpoint")["id"]
        location = self.memory / "checkpoints"
        marker = location / "latest.json"
        original = marker.read_bytes()
        marker.write_text("{", encoding="utf-8")
        recovered = self.ud("recover")
        self.assertEqual(recovered["checkpoint"], second)
        self.assertIn("newest intact", recovered["fallback"])
        self.assertEqual(marker.read_text(encoding="utf-8"), "{")
        marker.write_bytes(original)
        manifest = json.loads((location / f"{second}.json").read_text(encoding="utf-8"))
        blob = location / "blobs" / (manifest["files"]["STATUS.md"] + ".txt")
        blob.write_text("Torn blob", encoding="utf-8")
        recovered = self.ud("recover")
        self.assertEqual(recovered["checkpoint"], first)
        self.assertEqual(recovered["modified"], ["STATUS.md"])
        self.ud("recover", second, code=2)
        self.assertEqual(self.ud("recover", "--apply", "STATUS.md")["checkpoint"], first)
        self.assertEqual(len(list((self.memory / "archive/recovery").glob("*-STATUS.md"))), 1)

    def test_a06_recovery_reports_added_removed_and_modified(self):
        self.rule("REMOVE", "Delete this in the fixture")
        self.rule("EDIT", "Old wording")
        point = self.ud("checkpoint")
        directory = self.memory / "records/requirements"
        (directory / "REMOVE.json").unlink()
        record = directory / "EDIT.json"
        row = json.loads(record.read_text(encoding="utf-8"))
        row["text"] = "New wording"
        record.write_text(json.dumps(row), encoding="utf-8")
        self.rule("ADD", "Added afterwards")
        diff = self.ud("recover", point["id"])
        self.assertEqual(diff["added"], ["records/requirements/ADD.json"])
        self.assertEqual(diff["removed"], ["records/requirements/REMOVE.json"])
        self.assertEqual(diff["modified"], ["records/requirements/EDIT.json"])
        self.assertEqual(set(diff["changed"]), set(diff["added"] + diff["removed"] + diff["modified"]))

    def verify(self, task, source, *options):
        return self.ud("verify", task, "--criterion", 1, "--label", "public-check", "--ref", source,
                       *options, "--", sys.executable, "-B", source)

    def test_a07_dependency_drift_propagates_and_retains_history(self):
        for task, dependency in (("A", None), ("B", "A"), ("C", "B"), ("D", "C")):
            (self.root / f"{task}.py").write_text("print('passed')\n", encoding="utf-8")
            self.task(task, *(("--depends", dependency) if dependency else ()))
            proof = self.verify(task, f"{task}.py")
            self.ud("tasks", "set", task, "--status", "verified")
        self.assertTrue((self.memory / f"records/evidence/{proof['id']}.json").is_file())
        (self.root / "A.py").write_text("print('different source')\n", encoding="utf-8")
        rows = {row["id"]: row for row in self.ud("tasks", "list")}
        for task in ("A", "B", "C", "D"):
            self.assertEqual(rows[task]["status"], "verified")
            self.assertEqual(rows[task]["current_status"], "not-verified")
            self.assertTrue(rows[task]["needs_reverification"])
        self.assertEqual(rows["D"]["blockers"], ["A"])
        self.assertEqual(self.ud("tasks", "show", "D")["current_status"], "not-verified")
        self.ud("tasks", "set", "D", "--status", "verified", code=2)
        self.verify("A", "A.py")
        self.assertEqual(self.ud("tasks", "show", "D")["current_status"], "verified")

    def test_a07_proof_links_command_result_criterion_and_source(self):
        self.task("GO", criterion="Script reports marker success.")
        source = b"print('marker success')\n"
        (self.root / "proof.py").write_bytes(source)
        proof = self.verify("GO", "proof.py", "--capture-output")
        record = self.memory / f"records/evidence/{proof['id']}.json"
        saved = json.loads(record.read_text(encoding="utf-8"))
        self.assertEqual(saved, proof)
        self.assertEqual(saved["criterion_text"], {"1": "Script reports marker success."})
        self.assertEqual(saved["command"], [sys.executable, "-B", "proof.py"])
        self.assertEqual(saved["executed"][1:], ["-B", "proof.py"])
        self.assertEqual(saved["cwd"], ".")
        self.assertEqual(saved["exit_code"], 0)
        self.assertIn("marker success", saved["output"])
        self.assertEqual(saved["output_sha256"], hashlib.sha256(saved["output"].encode()).hexdigest())
        self.assertEqual(saved["refs"][0]["sha256"], hashlib.sha256(source).hexdigest())
        self.ud("tasks", "set", "GO", "--status", "verified")
        for field in ("criterion_text", "command", "executed", "cwd", "timeout", "output"):
            del saved[field]
        record.write_text(json.dumps(saved), encoding="utf-8")
        self.assertEqual(self.ud("tasks", "show", "GO")["current_status"], "verified")

    def test_a08_modlog_approval_is_explicit_idempotent_and_preserves_sources(self):
        modder = self.root / "modder-fixture"
        modder.mkdir()
        original = b"# MODLOG\r\n\r\nPrior fix from an isolated fixture.\r\n"
        (modder / "MODLOG.md").write_bytes(original)
        config = b'{"foreign":true}\n'
        (modder / "config.json").write_bytes(config)
        journal = self.memory / "DEVLOG.md"
        untouched = journal.read_bytes()
        self.assertEqual(self.ud("migrate", modder, "--kind", "modder")["written"], [])
        identifier, = self.ud("migrate", modder, "--kind", "modder", "--apply")["written"]
        self.assertEqual(journal.read_bytes(), untouched)
        approved = self.ud("migrate-approve", identifier)
        self.assertTrue(approved["approved"])
        self.assertEqual((self.memory / approved["archive"]).read_bytes(), original)
        self.assertIn("Prior fix", journal.read_text(encoding="utf-8"))
        self.assertFalse(self.ud("migrate-approve", identifier)["approved"])
        rolled = self.ud("compact")["archive"]
        self.assertFalse(self.ud("migrate-approve", identifier)["approved"])
        marker = f"<!-- ud-modlog:{identifier} -->"
        self.assertNotIn(marker, journal.read_text(encoding="utf-8"))
        self.assertEqual((self.memory / rolled).read_text(encoding="utf-8").count(marker), 1)
        self.assertEqual((modder / "MODLOG.md").read_bytes(), original)
        self.assertEqual((modder / "config.json").read_bytes(), config)


if __name__ == "__main__":
    unittest.main()
