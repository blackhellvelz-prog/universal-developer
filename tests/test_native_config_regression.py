"""Regressions for native hook behavior when project configuration cannot be read."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
MEMORY = ".universal-developer"
SECRET = "ud-regression-private-12345"
CONFIG_ERROR = "project configuration is damaged or unavailable"


class NativeConfigRegressionTest(unittest.TestCase):
    def setUp(self):
        lab = Path(os.environ.get("UD_TEST_ROOT", ROOT / "build"))
        lab.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="ud-hook-config-", dir=lab)
        self.addCleanup(temporary.cleanup)
        self.lab = Path(temporary.name)
        archive = os.environ.get("UD_AUDIT_PYZ")
        self.launcher = [str(Path(archive).resolve())] if archive else ["-m", "ud"]

    def cli(self, *args, payload=None):
        result = subprocess.run(
            [sys.executable, "-B", *self.launcher, *args], cwd=ROOT,
            input=json.dumps(payload) if payload is not None else None,
            capture_output=True, encoding="utf-8", timeout=45,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def project(self, name, initialize=True):
        root = self.lab / name
        root.mkdir()
        if initialize:
            self.cli("--project", str(root), "init")
        else:
            (root / ".git").mkdir()
        return root

    def hook(self, platform, event, roots, *, cwd=None):
        if platform.startswith("antigravity"):
            payload = {"workspacePaths": [str(root) for root in roots], "conversationId": "n03-fixture"}
        else:
            payload = {"cwd": str(roots[0]), "session_id": "n03-fixture"}
        if cwd is not None:
            payload["cwd"] = str(cwd)
        return self.cli("_hook", platform, event, payload=payload)

    def assert_skipped(self, platform, event, result, *, diagnostic):
        expected = {"decision": "stop"} if platform.startswith("antigravity") and event == "Stop" else {}
        self.assertEqual(json.loads(result.stdout), expected, result.stderr)
        if diagnostic:
            self.assertIn(CONFIG_ERROR, result.stderr)
            self.assertNotIn("checkpoint failed", result.stderr)
            self.assertNotIn(str(self.lab.resolve()), result.stderr)
            self.assertNotIn(SECRET, result.stderr + result.stdout)
        else:
            self.assertEqual(result.stderr, "")

    def assert_no_state(self, root):
        self.assertFalse((root / MEMORY / "checkpoints").exists())
        self.assertFalse((root / MEMORY / "runtime").exists())

    def test_absent_configuration_and_disabled_projects_are_quiet(self):
        missing = self.project("missing", initialize=False)
        incomplete = self.project("incomplete", initialize=False)
        (incomplete / MEMORY).mkdir()
        disabled = self.project("disabled")
        self.cli("--project", str(disabled), "activation", "disable")
        for root in (missing, incomplete, disabled):
            for platform in ("antigravity", "codex"):
                with self.subTest(root=root.name, platform=platform):
                    result = self.hook(platform, "Stop", [root])
                    self.assert_skipped(platform, "Stop", result, diagnostic=False)
                    self.assert_no_state(root)

    def test_damaged_configuration_reports_without_exposing_contents(self):
        project = self.project("damaged")
        config = project / MEMORY / "project.json"
        examples = (f'{{"password": "{SECRET}"'.encode(), b"[]", b"\xff", b'{"schema": 99, "id": "x"}',
                    b'{"schema": 1, "id": "x", "active": "false"}')
        for index, example in enumerate(examples):
            config.write_bytes(example)
            for event in ("SessionStart", "Stop"):
                with self.subTest(example=index, event=event):
                    result = self.hook("antigravity", event, [project])
                    self.assert_skipped("antigravity", event, result, diagnostic=True)
            self.assertEqual(config.read_bytes(), example)
            self.assert_no_state(project)
        result = self.hook("codex", "Stop", [project])
        self.assert_skipped("codex", "Stop", result, diagnostic=True)

    def test_unavailable_config_path_reports_without_os_permissions(self):
        project = self.project("unavailable")
        config = project / MEMORY / "project.json"
        config.unlink()
        config.mkdir()
        result = self.hook("antigravity", "Stop", [project])
        self.assert_skipped("antigravity", "Stop", result, diagnostic=True)
        self.assertTrue(config.is_dir())
        self.assert_no_state(project)

    @unittest.skipUnless(os.name == "nt", "Windows provides exclusive byte-range locking")
    def test_config_read_denied_reports_without_modifying_access_rights(self):
        import msvcrt

        project = self.project("locked")
        config = project / MEMORY / "project.json"
        original = config.read_bytes()
        with config.open("r+b") as stream:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                result = self.hook("antigravity", "Stop", [project])
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        self.assert_skipped("antigravity", "Stop", result, diagnostic=True)
        self.assertEqual(config.read_bytes(), original)
        self.assert_no_state(project)

    def test_damaged_mount_blocks_neighbor_selection_even_with_cwd(self):
        healthy = self.project("healthy")
        damaged = self.project("damaged")
        (damaged / MEMORY / "project.json").write_text(f"invalid {SECRET}", encoding="utf-8")
        for order in ([healthy, damaged], [damaged, healthy]):
            for cwd in (None, healthy, damaged):
                for event in ("SessionStart", "Stop"):
                    with self.subTest(first=order[0].name, cwd=cwd and cwd.name, event=event):
                        result = self.hook("antigravity", event, order, cwd=cwd)
                        self.assert_skipped("antigravity", event, result, diagnostic=True)
        self.assert_no_state(healthy)
        self.assert_no_state(damaged)

    def test_missing_and_disabled_mounts_allow_one_healthy_legacy_project(self):
        missing = self.project("missing", initialize=False)
        disabled = self.project("disabled")
        self.cli("--project", str(disabled), "activation", "disable")
        healthy = self.project("healthy")
        config = healthy / MEMORY / "project.json"
        contents = json.loads(config.read_text(encoding="utf-8"))
        del contents["active"]
        config.write_text(json.dumps(contents), encoding="utf-8")
        roots = [disabled, healthy, missing]
        start = self.hook("antigravity", "SessionStart", roots)
        self.assertEqual(start.stderr, "")
        packet = json.loads(start.stdout)["injectSteps"][0]["userMessage"]
        self.assertIn("ud resume", packet)
        self.assertIn("# Universal Developer", packet)
        stop = self.hook("antigravity", "Stop", roots)
        self.assert_skipped("antigravity", "Stop", stop, diagnostic=False)
        self.assertTrue((healthy / MEMORY / "checkpoints" / "latest.json").is_file())
        self.assert_no_state(disabled)
        self.assert_no_state(missing)


if __name__ == "__main__":
    unittest.main()
