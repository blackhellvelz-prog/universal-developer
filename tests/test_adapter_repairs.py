"""Regressions for host lifecycle and shared installation receipts."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class AdapterRepairTest(unittest.TestCase):
    def setUp(self):
        lab = Path(os.environ.get("UD_TEST_ROOT", ROOT / "build"))
        lab.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(prefix="ud-adapter-", dir=lab)
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.project = self.directory / "project"
        self.project.mkdir()
        self.obj("init")

    def ud(self, *args, root=None, payload=None, env=None):
        launcher = [os.environ["UD_AUDIT_PYZ"]] if os.environ.get("UD_AUDIT_PYZ") else ["-m", "ud"]
        result = subprocess.run(
            [sys.executable, "-B", *launcher, "--project", str(root or self.project), *args],
            cwd=ROOT, encoding="utf-8", capture_output=True, timeout=45,
            input=json.dumps(payload) if payload is not None else None, env=env,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def obj(self, *args, **kwargs):
        return json.loads(self.ud(*args, **kwargs).stdout)

    def memory_exists(self, project, relative):
        return (project / ".universal-developer" / relative).is_file()

    def launcher_environment(self):
        prefix = self.directory / "test-launchers"
        prefix.mkdir()
        launcher = prefix / ("ud.cmd" if os.name == "nt" else "ud")
        launcher.write_bytes(b"")
        launcher.chmod(0o755)
        return {**os.environ, "PATH": str(prefix) + os.pathsep + os.environ["PATH"]}

    def test_failed_stop_is_observable_and_keeps_the_last_checkpoint(self):
        payload = {"cwd": str(self.project), "session_id": "regression-session"}
        self.obj("_hook", "codex", "Stop", payload=payload)
        before = self.obj("sessions", "history")[0]
        checkpoint_id = before["checkpoint"]

        pointer = self.project / ".universal-developer/checkpoints/latest.json"
        broken = b"corrupted fixture"
        pointer.write_bytes(broken)
        failed = self.ud("_hook", "codex", "Stop", payload=payload)
        self.assertEqual(json.loads(failed.stdout), {})
        self.assertIn("checkpoint failed", failed.stderr)
        self.assertNotIn(broken.decode(), failed.stderr)
        self.assertEqual(pointer.read_bytes(), broken)
        history = self.obj("sessions", "history")[0]
        self.assertEqual(history["events"]["Stop"], 2)
        self.assertEqual(history["checkpoint"], checkpoint_id)
        self.assertEqual(history["last_checkpoint_error"]["event"], "Stop")
        self.assertEqual(self.obj("recover", checkpoint_id)["changed"], [])

        fixed = self.obj("checkpoint", "--reason", "after failed hook")
        successful = self.ud("_hook", "codex", "Stop", payload=payload)
        self.assertEqual(successful.stderr, "")
        history = self.obj("sessions", "history")[0]
        self.assertEqual(history["checkpoint"], fixed["id"])
        self.assertNotIn("last_checkpoint_error", history)

    def test_antigravity_stop_selects_only_one_verified_workspace(self):
        other = self.directory / "other"
        other.mkdir()
        (other / ".git").mkdir()
        payload = {"workspacePaths": [str(other), str(self.project)], "conversationId": "agm-test"}
        selected = self.ud("_hook", "antigravity", "Stop", payload=payload)
        self.assertEqual(json.loads(selected.stdout), {"decision": "stop"}, selected.stderr)
        self.assertTrue(self.memory_exists(self.project, "checkpoints/latest.json"), selected.stderr)
        self.assertFalse(self.memory_exists(other, "checkpoints/latest.json"))

        nested = self.project / "unregistered-mount"
        nested.mkdir()
        self.obj("_hook", "antigravity", "Stop",
                 payload={"workspacePaths": [str(nested)], "conversationId": "must-not-write-to-parent"})
        self.assertEqual(len(self.obj("sessions", "history")), 1)

        self.obj("init", root=other)
        ambiguous = self.ud("_hook", "antigravity", "Stop", payload=payload)
        self.assertEqual(json.loads(ambiguous.stdout), {"decision": "stop"})
        self.assertIn("multiple active workspace roots", ambiguous.stderr)
        self.assertEqual(self.obj("sessions", "history")[0]["events"]["Stop"], 1)
        self.assertEqual(self.obj("sessions", "history", root=other), [])

        outside = self.directory / "outside"
        outside.mkdir()
        self.obj("init", root=outside)
        self.obj("_hook", "antigravity", "Stop", payload={**payload, "cwd": str(outside)})
        self.assertEqual(self.obj("sessions", "history", root=outside), [])
        self.assertEqual(self.obj("_hook", "antigravity", "Stop", payload={**payload, "cwd": str(other)}),
                         {"decision": "stop"})
        self.assertTrue(self.memory_exists(other, "checkpoints/latest.json"))
        self.assertEqual(self.obj("sessions", "history")[0]["events"]["Stop"], 1)

        pointer = other / ".universal-developer/checkpoints/latest.json"
        pointer.write_text("corrupted fixture", encoding="utf-8")
        failed = self.ud("_hook", "antigravity", "Stop", payload={**payload, "cwd": str(other)})
        self.assertEqual(json.loads(failed.stdout), {"decision": "stop"})
        self.assertIn("checkpoint failed", failed.stderr)
        self.assertEqual(self.obj("sessions", "history", root=other)[0]["last_checkpoint_error"]["event"], "Stop")

    def test_shared_skills_record_owners_in_both_installation_orders(self):
        for first, second in (("codex", "antigravity"), ("antigravity", "codex")):
            with self.subTest(first=first):
                self.obj("install", first, "--skill", "ud-resume", "--skill", "ud-deliver")
                self.obj("install", second, "--skill", "ud-resume", "--skill", "ud-learn")
                base = self.project / ".agents/skills"
                common = base / "ud-resume/SKILL.md"
                result = self.obj("uninstall", first)
                self.assertEqual(result["changed"], [".agents/skills/ud-deliver/SKILL.md"])
                self.assertTrue(common.is_file())
                self.assertTrue((base / "ud-learn/SKILL.md").is_file())
                self.obj("uninstall", second)
                self.assertFalse(common.exists())

    def test_shared_antigravity_hook_survives_the_first_uninstall(self):
        env = self.launcher_environment()
        for first, second in (("antigravity", "antigravity-cli"), ("antigravity-cli", "antigravity")):
            with self.subTest(first=first):
                self.obj("install", first, "--hooks", env=env)
                config = self.project / ".agents/hooks.json"
                content = config.read_bytes()
                second_install = self.obj("install", second, "--hooks", env=env)
                self.assertEqual(second_install["changed"], [])
                self.obj("uninstall", first)
                self.assertEqual(config.read_bytes(), content)
                self.obj("uninstall", second)
                self.assertFalse(config.exists())

    def test_unattributed_legacy_receipts_and_foreign_hook_are_preserved(self):
        env = self.launcher_environment()
        self.obj("install", "antigravity", "--hooks", "--skill", "ud-resume", env=env)
        for name in ("project-shared-skills.json", "project-agents-hooks.json.json"):
            receipt = self.project / ".universal-developer/installs" / name
            files = json.loads(receipt.read_text(encoding="utf-8"))["files"]
            receipt.write_text(json.dumps(files), encoding="utf-8")
        config = self.project / ".agents/hooks.json"
        original = config.read_bytes()
        self.obj("install", "antigravity-cli", "--hooks", "--skill", "ud-resume", env=env)
        removal = self.obj("uninstall", "antigravity-cli")
        self.assertEqual(set(removal["conflicts"]), {".agents/skills/ud-resume/SKILL.md", ".agents/hooks.json"})
        self.assertEqual(config.read_bytes(), original)
        self.assertTrue((self.project / ".agents/skills/ud-resume/SKILL.md").is_file())

        foreign = b'{"somebody-else": {}}'
        config.write_bytes(foreign)
        result = self.obj("install", "antigravity", "--hooks", env=env)
        self.assertIn(".agents/hooks.json", result["conflicts"])
        self.assertEqual(config.read_bytes(), foreign)


if __name__ == "__main__":
    unittest.main()
