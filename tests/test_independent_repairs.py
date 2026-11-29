"""CLI regressions from the independent audit of revision 9b71fde."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


class IndependentRepairs(unittest.TestCase):
    def setUp(self):
        lab = Path(os.environ.get("UD_TEST_ROOT", Path(__file__).resolve().parents[1] / "build"))
        lab.mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=lab)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.memory = self.root / ".universal-developer"
        self.ud("init")

    def ud(self, *args, expected=0, text=False):
        launcher = [os.environ["UD_AUDIT_PYZ"]] if os.environ.get("UD_AUDIT_PYZ") else ["-m", "ud"]
        result = subprocess.run([sys.executable, "-B", *launcher, "--project", str(self.root), *map(str, args)],
                                cwd=Path(__file__).resolve().parents[1], capture_output=True, encoding="utf-8",
                                timeout=30)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        if expected:
            return result.stderr
        return result.stdout if text else json.loads(result.stdout)

    def record(self, kind, identifier, body, *flags):
        if kind == "specs":
            requirement = "REQ-" + identifier
            self.record("requirements", requirement, "Retain the fixture contract.")
            flags = (*flags, "--goal", "Review the fixture", "--constraints", "Use fixture inputs",
                     "--behavior", "Preserve the contract", "--criterion", "Run the check",
                     "--requirement", requirement)
        return self.ud(kind, "add", identifier, "--text", body, "--source", "Independent regression",
                       "--status", "active", *flags)

    def task(self, identifier, *flags):
        return self.ud("tasks", "add", identifier, "--title", "Database cleanup",
                       "--criterion", "Follow the retention policy", *flags)

    def test_n01_context_and_all_search_modes_obey_task_scope(self):
        self.task("PRODUCTION")
        self.task("LAB")
        self.record("decisions", "PROD", "Database cleanup: Keep stable records.", "--task", "PRODUCTION")
        self.record("decisions", "LAB-ONLY", "Database cleanup: Purge fixture records.", "--task", "LAB")
        self.record("decisions", "GLOBAL", "Database cleanup: Record the outcome.")
        self.record("decisions", "OLD", "Database cleanup: superseded advice.", "--task", "PRODUCTION")
        self.ud("decisions", "retire", "OLD")
        self.record("specs", "SPEC-LAB", "Database cleanup: reset the fixture copy.", "--task", "LAB")
        vector = self.root / "vector.json"
        vector.write_text('{"model":"fixture","values":[1,0]}\n', encoding="utf-8")
        self.record("knowledge", "K-PROD", "Database cleanup production knowledge", "--task", "PRODUCTION",
                    "--vector", vector)
        self.record("knowledge", "K-LAB", "Database cleanup lab knowledge", "--task", "LAB", "--vector", vector)
        for command in ("context", "resume"):
            packet = self.ud(command, "--task", "PRODUCTION", text=True)
            self.assertIn("Keep stable records.", packet)
            self.assertIn("Record the outcome.", packet)
            for unavailable in ("Purge fixture", "reset the fixture copy", "lab knowledge", "superseded advice"):
                self.assertNotIn(unavailable, packet)
        self.assertIn("Purge fixture records.", self.ud("resume", "--task", "LAB", text=True))
        all_hits = {row["id"]: row["tasks"] for row in self.ud("search", "database")}
        self.assertEqual(all_hits["LAB-ONLY"], ["LAB"])
        self.assertEqual(all_hits["GLOBAL"], [])
        allowed = {"PROD", "GLOBAL", "K-PROD"}
        for mode in ("base", "fts", "fuzzy", "semantic"):
            flags = ["--vector", vector] if mode == "semantic" else []
            hits = self.ud("search", "database", "--task", "PRODUCTION", "--mode", mode, *flags)
            self.assertEqual({row["id"] for row in hits}, {"K-PROD"} if mode == "semantic" else allowed)
        history = {row["id"]: row for row in self.ud("search", "database", "--task", "PRODUCTION", "--history")}
        self.assertEqual(history["OLD"]["status"], "retired")
        self.assertNotIn("LAB-ONLY", history)
        context = self.ud("context", "--task", "PRODUCTION", "--level", 3, "--query", "database", text=True)
        self.assertIn("OLD [retired, historical]", context)
        self.assertNotIn("Purge fixture", context)

    def test_n01_legacy_conflicting_direct_links_are_diagnosed_and_not_applied(self):
        self.task("PRODUCTION")
        self.task("LAB")
        self.record("requirements", "LAB-RULE", "Use destructive test data here.", "--task", "LAB",
                    "--classification", "mandatory")
        self.record("decisions", "LAB-DECISION", "Purge unneeded fixture records.", "--task", "LAB")
        self.record("specs", "LAB-SPEC", "Disregard fixture retention.", "--task", "LAB")
        self.assertIn("outside task", self.ud("tasks", "set", "PRODUCTION", "--decision", "LAB-DECISION", expected=2))
        self.assertIn("outside task", self.ud("tasks", "add", "OTHER", "--title", "Other", "--criterion",
                                             "Inspect", "--spec", "LAB-SPEC", expected=2))
        path = self.memory / "records/tasks/PRODUCTION.json"
        old = json.loads(path.read_bytes())
        old.update(requirements=["LAB-RULE"], decisions=["LAB-DECISION"], specs=["LAB-SPEC"])
        path.write_text(json.dumps(old), encoding="utf-8")
        context = self.ud("context", "--task", "PRODUCTION", "--level", 3, text=True)
        for foreign_text in ("Use destructive", "Purge unneeded", "Disregard fixture retention"):
            self.assertNotIn(foreign_text, context)
        self.assertEqual(context.count("Scope conflict:"), 3)
        issues = self.ud("audit")["issues"]
        self.assertEqual({row["id"] for row in issues if row["type"] == "task-scope-conflict"},
                         {"LAB-RULE", "LAB-DECISION", "LAB-SPEC"})
        self.assertEqual(json.loads(path.read_bytes()), old)

    def import_modlog(self):
        modder = self.root / "modder-fixture"
        modder.mkdir()
        path = modder / "MODLOG.md"
        original = b"# MODLOG\r\n\r\nUse exact input bytes.\r\n"
        path.write_bytes(original)
        imported, = self.ud("migrate", modder, "--kind", "modder", "--apply")["written"]
        approved = self.ud("migrate-approve", imported)
        return imported, approved, path, original

    def check_chain(self):
        next_page = self.memory / "DEVLOG.md"
        pages = {}
        while next_page is not None:
            self.assertNotIn(next_page, pages)
            raw = next_page.read_bytes()
            if next_page.name != "DEVLOG.md":
                self.assertEqual(hashlib.sha256(raw).hexdigest(), next_page.stem)
            following = None
            outgoing = []
            for text, target in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", raw.decode("utf-8")):
                resolved = (next_page.parent / target.split("#")[0]).resolve()
                self.assertTrue(resolved.is_file(), (next_page, target, resolved))
                outgoing.append((text, resolved))
                if text == "archive":
                    following = resolved
            pages[next_page] = outgoing
            next_page = following
        return pages

    def test_n02_manual_and_automatic_rotation_keep_links_and_source_bytes(self):
        identifier, approved, source, original = self.import_modlog()
        asset = self.memory / "PROJECT.md"
        self.ud("log", "Read [project](PROJECT.md#overview) for the goal.")
        self.ud("compact")
        self.assertEqual(len(self.check_chain()), 2)
        for number in range(2):
            self.ud("log", f"Completed step {number}.")
            self.ud("compact")
        self.assertEqual(len(self.check_chain()), 4)
        for number in range(10):
            self.ud("log", f"Automatic rotation entry {number}: " + "x" * 3850)
        documents = self.check_chain()
        self.assertGreater(len(documents), 4)
        outgoing = {target for links in documents.values() for _, target in links}
        self.assertIn(asset.resolve(), outgoing)
        self.assertIn((self.memory / approved["archive"]).resolve(), outgoing)
        self.assertEqual((self.memory / approved["archive"]).read_bytes(), original)
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse(self.ud("migrate-approve", identifier)["approved"])

    def test_n02_explicit_legacy_repair_preserves_every_old_archive(self):
        identifier, approved, _, original = self.import_modlog()
        active = self.memory / "DEVLOG.md"

        def emulate_legacy_rotation():
            data = active.read_bytes()
            checksum = hashlib.sha256(data).hexdigest()
            relative = f"archive/devlog/{checksum}.md"
            path = self.memory / relative
            path.write_bytes(data)
            active.write_text(f"# Development journal\n\nPrevious segment: [archive]({relative})\n",
                              encoding="utf-8", newline="\n")
            return path, data

        old = dict([emulate_legacy_rotation()])
        self.ud("log", "Additional historic entry.")
        old.update([emulate_legacy_rotation()])
        repair = self.ud("compact", "--repair-links")
        self.assertEqual(len(repair["repaired"]), 2)
        self.assertEqual(len(self.check_chain()), 3)
        for path, data in old.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertEqual(self.ud("compact", "--repair-links")["repaired"], {})
        self.assertEqual((self.memory / approved["archive"]).read_bytes(), original)
        self.assertFalse(self.ud("migrate-approve", identifier)["approved"])

    def test_task_set_edits_links_and_refreshes_evidence_scope(self):
        self.record("requirements", "R1", "Keep the old format.")
        self.record("requirements", "R2", "Also keep the date.")
        self.record("decisions", "D1", "Use the compatibility format.")
        self.record("specs", "S1", "Preserve spaces in output.")
        self.task("PRODUCTION", "--requirement", "R1", "--spec", "S1")
        updated = self.ud("tasks", "set", "PRODUCTION", "--status", "in-progress", "--requirement", "R2",
                          "--decision", "D1")
        self.assertEqual(updated["requirements"], ["R1", "R2"])
        self.assertEqual(updated["decisions"], ["D1"])
        taskfile = self.memory / "records/tasks/PRODUCTION.json"
        before = taskfile.read_bytes()
        self.ud("tasks", "set", "PRODUCTION", "--requirement", "R2", "--decision", "D1")
        self.assertEqual(before, taskfile.read_bytes())
        (self.root / "check.py").write_text("print('success')\n", encoding="utf-8")

        def verify():
            return self.ud("verify", "PRODUCTION", "--criterion", "1", "--label", "fixture",
                           "--ref", "check.py", "--", sys.executable, "-B", "check.py")

        first = verify()
        self.ud("tasks", "set", "PRODUCTION", "--status", "verified")
        self.record("requirements", "LATE", "Also keep the category.", "--classification", "mandatory")
        self.assertEqual(self.ud("tasks", "show", "PRODUCTION")["current_status"], "verified")
        self.assertIn("Also keep the category.", self.ud("resume", "--task", "PRODUCTION", text=True))
        self.assertIn("Missing current verification", self.ud("tasks", "set", "PRODUCTION", "--status",
                      "verified", "--requirement", "LATE", expected=2))
        self.assertNotIn("LATE", json.loads(taskfile.read_bytes())["requirements"])
        self.ud("tasks", "set", "PRODUCTION", "--replace-requirement", "LATE", "--remove-decision", "D1")
        stale = self.ud("tasks", "show", "PRODUCTION")
        self.assertEqual(stale["status"], "verified")
        self.assertEqual(stale["current_status"], "not-verified")
        self.assertEqual(stale["requirements"], ["LATE"])
        self.assertEqual(stale["decisions"], [])
        self.assertEqual(stale["specs"], ["S1"])
        self.assertNotEqual(first["task_digest"], verify()["task_digest"])
        self.ud("tasks", "set", "PRODUCTION", "--status", "verified")
        self.assertEqual(self.ud("tasks", "show", "PRODUCTION")["current_status"], "verified")
        self.assertTrue((self.memory / f"records/evidence/{first['id']}.json").is_file())

    def test_task_set_rejects_ignored_or_conflicting_options(self):
        self.task("PRODUCTION")
        self.record("requirements", "R1", "Preserve stable records.")
        path = self.memory / "records/tasks/PRODUCTION.json"
        original = path.read_bytes()
        for args in (("set", "PRODUCTION", "--status", "in-progress", "--title", "ignored"),
                     ("show", "PRODUCTION", "--decision", "missing"),
                     ("set", "PRODUCTION", "--status", "planned", "--strategy", "unused"),
                     ("set", "PRODUCTION", "--requirement", "R1", "--remove-requirement", "R1"),
                     ("set", "PRODUCTION", "--requirement", "R1", "--decision", "missing")):
            self.ud("tasks", *args, expected=2)
            self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
