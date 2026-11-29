"""Regression fixtures for bounded host delivery, read-only retrieval, and capture."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from ud import sessions
from ud.storage import Workspace


ROOT = Path(__file__).resolve().parents[1]


class ReleaseContinuityTest(unittest.TestCase):
    def setUp(self):
        directory = Path(os.environ.get("UD_TEST_ROOT", ROOT / "build"))
        directory.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="ud-release-", dir=directory)
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.project = self.base / "project"
        self.project.mkdir()
        self.memory = self.project / ".universal-developer"
        self.obj("init")

    def cli(self, *args, stdin="", code=0, env=None):
        launcher = [os.environ["UD_AUDIT_PYZ"]] if os.environ.get("UD_AUDIT_PYZ") else ["-m", "ud"]
        result = subprocess.run([sys.executable, "-B", *launcher, "--project", str(self.project),
                                 *map(str, args)], cwd=ROOT, encoding="utf-8", input=stdin,
                                capture_output=True, timeout=40, env=env)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def obj(self, *args, **kwargs):
        return json.loads(self.cli(*args, **kwargs).stdout)

    def task(self, identifier):
        self.obj("tasks", "add", identifier, "--title", "Prepare local output",
                 "--criterion", "Retain the agreed output.")

    def rule(self, identifier, text, *flags):
        self.obj("requirements", "add", identifier, "--source", "Synthetic owner",
                 "--classification", "mandatory", "--status", "active", "--text", text, *flags)

    def hook(self, platform, event, **patches):
        payload = ({"conversationId": "fixture", "workspacePaths": [str(self.project)]}
                   if platform == "antigravity" else {"session_id": "fixture", "cwd": str(self.project)})
        result = self.cli("_hook", platform, event, stdin=json.dumps({**payload, **patches}))
        return json.loads(result.stdout), result.stderr

    def test_native_payloads_repeat_after_compact_and_only_on_update_during_session(self):
        self.task("WIRE")
        self.obj("tasks", "set", "WIRE", "--status", "in-progress")
        self.rule("FORMAT", "Preserve the indigo marker.", "--task", "WIRE")
        self.obj("decisions", "add", "LEGACY", "--source", "Fixture", "--status", "active",
                 "--text", "Use withdrawn floating point.")
        self.obj("tasks", "set", "WIRE", "--decision", "LEGACY")
        self.obj("decisions", "retire", "LEGACY")
        self.obj("knowledge", "add", "RELATED", "--source", "Fixture", "--status", "active",
                 "--task", "WIRE", "--text", "Serialization emits contiguous bytes.")
        self.obj("update", "HANDOFF.md", "--text", "Next run the reference check.")
        first, stderr = self.hook("codex", "SessionStart", source="startup")
        self.assertFalse(stderr)
        package = first["hookSpecificOutput"]["additionalContext"]
        for text in ("Preserve the indigo marker.", "Serialization emits contiguous bytes.",
                     "LEGACY [retired, historical]", "Next run the reference check."):
            self.assertIn(text, package)
        self.assertNotIn("Use withdrawn floating point.", package)
        self.assertEqual(self.hook("codex", "UserPromptSubmit")[0], {})
        self.assertEqual(self.hook("codex", "PostCompact")[0], {})
        self.assertEqual(self.hook("codex", "SessionStart", source="compact")[0], first)
        self.rule("LATE", "Keep the ruby marker.", "--task", "WIRE")
        turn, _ = self.hook("codex", "UserPromptSubmit")
        self.assertIn("Keep the ruby marker.", turn["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.hook("codex", "UserPromptSubmit")[0], {})
        gravity, _ = self.hook("antigravity", "SessionStart")
        self.assertIn("Keep the ruby marker.", gravity["injectSteps"][0]["userMessage"])
        self.assertEqual(self.hook("antigravity", "PreInvocation")[0], {})
        found = {row["platform"]: row for row in self.obj("sessions", "history")}
        self.assertEqual(found["codex"]["context_offer"]["count"], 3)
        self.assertEqual(found["antigravity"]["context_offer"]["count"], 1)

    def test_hook_budget_preserves_notice_and_is_project_local(self):
        for number in range(8):
            self.rule(f"REQ-{number}", f"Mandatory fixture rule {number}. " + "m" * 120)
        self.obj("sessions", "context-budget", "512")
        reply, _ = self.hook("codex", "SessionStart")
        body = reply["hookSpecificOutput"]["additionalContext"]
        self.assertIn("Incomplete context", body)
        self.assertIn("ud requirements list", body)
        self.assertLessEqual(len(body.partition("\n")[2]), 600)
        self.obj("activation", "disable")
        self.assertEqual(self.hook("codex", "SessionStart"), ({}, ""))

    def mcp(self, query_args):
        data = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                 "params": {"name": "ud_search", "arguments": query_args}}]
        wire = "".join(json.dumps(record) + "\n" for record in data)
        return json.loads(self.cli("mcp", stdin=wire).stdout.splitlines()[1])["result"]

    def test_mcp_scoped_index_is_read_only_and_fallback_is_visible(self):
        for task in ("LEFT", "RIGHT"):
            self.task(task)
            self.obj("knowledge", "add", task, "--source", "Fixture", "--status", "active",
                     "--task", task, "--text", f"Output retention policy for {task}.")
        reply = self.mcp({"query": "retention", "task": "LEFT", "mode": "fts"})
        self.assertEqual(reply["structuredContent"]["mode"], "fts")
        self.assertEqual([item["id"] for item in json.loads(reply["content"][0]["text"])], ["LEFT"])
        self.assertFalse((self.memory / "index.sqlite").exists())
        reply = self.mcp({"query": "retention", "task": "RIGHT", "mode": "semantic"})
        self.assertEqual(reply["structuredContent"]["mode"], "base")
        self.assertIn("No compatible vectors", reply["structuredContent"]["fallback"])
        actual = self.cli("search", "retention", "--task", "RIGHT", "--mode", "semantic")
        self.assertIn("Using base search", actual.stderr)
        self.assertEqual(json.loads(actual.stdout), json.loads(reply["content"][0]["text"]))

    @staticmethod
    def transcript_row(message):
        return {"type": "response_item", "timestamp": "2026-01-01T00:00:00Z",
                "payload": {"type": "message", "role": "user",
                            "content": [{"type": "input_text", "text": message}]}}

    def test_capture_scopes_provenance_partial_lines_and_materialized_queue(self):
        for task in ("FIRST", "SECOND"):
            self.task(task)
        self.obj("tasks", "set", "FIRST", "--status", "in-progress")
        folder = self.base / "sources"
        folder.mkdir()
        trace = folder / "trace.jsonl"
        header = {"type": "session_meta", "payload": {"cwd": str(self.project), "id": "fixture"}}
        message = self.transcript_row("We decided to use the obsidian formatter.")
        incomplete = self.transcript_row("Decision: The pending draft must stay isolated.")
        lines = (json.dumps(header) + "\n" + json.dumps(message) + "\n" + json.dumps(incomplete)).encode("utf-8")
        trace.write_bytes(lines)
        self.obj("sessions", "capture-enable", "codex", folder, "--heuristic")
        self.hook("codex", "Stop", transcript_path=str(trace))
        row, = self.obj("learn", "queue")
        self.assertEqual((row["speaker"], row["provenance"]["task"], row["provenance"]["method"]),
                         ("user", "FIRST", "local-prose"))
        self.assertEqual(row["provenance"]["record_sha256"], hashlib.sha256(json.dumps(message).encode()).hexdigest())
        self.assertTrue(self.obj("sessions", "history")[0]["capture"]["partial"])
        self.hook("codex", "Stop", transcript_path=str(trace))
        self.assertEqual(self.obj("sessions", "history")[0]["capture"]["state"], "replayed")
        self.obj("learn", "approve", row["id"])
        self.obj("tasks", "set", "FIRST", "--status", "implemented")
        self.obj("tasks", "set", "SECOND", "--status", "in-progress")
        trace.write_bytes(lines + b"\n")
        self.hook("codex", "Stop", transcript_path=str(trace))
        queue = self.obj("learn", "queue")
        self.assertEqual(len(queue), 2)
        self.assertTrue(all(candidate["provenance"]["task"] == "SECOND" for candidate in queue))
        self.assertEqual(self.obj("search", "obsidian", "--task", "SECOND"), [])
        self.assertEqual(len(self.obj("search", "obsidian", "--task", "FIRST")), 1)
        point = self.obj("recover")["checkpoint"]
        manifest_path = self.memory / "checkpoints" / (point + ".json")
        self.assertEqual(json.loads(manifest_path.read_bytes())["schema"], 3)
        self.obj("checkpoint", "--reason", "Second intact checkpoint")
        (self.memory / "checkpoints/latest.json").write_text("{", encoding="utf-8")
        self.assertIn("newest intact", self.obj("recover")["fallback"])
        restored = self.base / "restored"
        self.obj("recover", point, "--materialize", restored)
        kept = restored / ".universal-developer/runtime/candidates"
        self.assertEqual(len(list(kept.glob("*.json"))), 3)
        self.assertFalse((kept.parent / "capture.json").exists())
        self.assertFalse((kept.parent / "capture-cursors").exists())

    def test_failed_candidate_write_does_not_advance_cursor(self):
        trace = self.base / "trace.jsonl"
        header = {"type": "session_meta", "payload": {"cwd": str(self.project), "id": "fixture"}}
        trace.write_text("\n".join(json.dumps(row) for row in (
            header, self.transcript_row("Decision: Save the whole test report before advancing.")
        )) + "\n", encoding="utf-8")
        workspace = Workspace(self.project)
        original = sessions.atomic

        def interrupted(target, value, **flags):
            if target.parent.name == "candidates":
                raise OSError("synthetic write interruption")
            return original(target, value, **flags)

        with patch.object(sessions, "atomic", side_effect=interrupted), self.assertRaises(OSError):
            sessions.learn(workspace, trace, "codex", apply=True, session_id="fixture")
        self.assertFalse(list((self.memory / "runtime/capture-cursors").glob("*.json")))
        retry = sessions.learn(workspace, trace, "codex", apply=True, session_id="fixture")
        self.assertEqual((retry["state"], retry["written"]), ("candidates-written", 1))


if __name__ == "__main__":
    unittest.main()
