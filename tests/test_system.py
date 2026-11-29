"""Integration and failure-path coverage of the installed boundaries."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
LAB = Path(os.environ["UD_TEST_ROOT"]) if "UD_TEST_ROOT" in os.environ else ROOT / "build"
LAB.mkdir(parents=True, exist_ok=True)


def run(args, **kwargs):
    return subprocess.run(args, encoding="utf-8", capture_output=True, timeout=45, **kwargs)


class SystemTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="ud-system-", dir=LAB)
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.project = self.directory / "project with spaces"
        self.project.mkdir()
        self.memory = self.project / ".universal-developer"

    def ud(self, *args, code=0, **kwargs):
        result = run([sys.executable, "-B", "-m", "ud", "--project", str(self.project), *args],
                     cwd=ROOT, **kwargs)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout

    def obj(self, *args, code=0, **kwargs):
        return json.loads(self.ud(*args, code=code, **kwargs))

    def git(self, *args):
        result = run(["git", "-c", "user.name=UD test", "-c", "user.email=ud@test.invalid",
                      "-C", str(self.project), *args], cwd=ROOT)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def task(self, name="TASK", *args):
        return self.obj("tasks", "add", name, "--title", "Validate ledger rounding", "--criterion",
                        "Use explicit decimal rounding", *args)

    def set_status(self, status, name="TASK", *args, code=0):
        return self.ud("tasks", "set", name, "--status", status, *args, code=code)

    def test_fresh_process_recovers_and_preserves_requirements(self):
        self.git("init")
        shutil.copy(EXAMPLES / "ledger/ledger.py", self.project)
        self.git("add", "ledger.py")
        commit = self.git("commit", "-m", "Base ledger")
        self.assertIn("Base ledger", commit)
        self.ud("init", "--name", "Ledger")
        self.obj("requirements", "add", "REQ", "--source", "User", "--classification", "mandatory",
                 "--status", "active", "--text", "Round final quotes HALF_UP to two decimal places")
        self.task("TASK", "--requirement", "REQ", "--specialization", "backend")
        self.set_status("in-progress")
        self.ud("update", "STATUS.md", "--text", "Finish ledger quote formatting.")
        self.ud("log", "The currency table is already correct.")
        self.ud("handoff", "--text", "Next: quantize in ledger.py before returning.")
        package = self.ud("resume", "--level", "4", "--budget", "1600")
        self.assertIn("Round final quotes HALF_UP", package)
        self.assertIn("Next: quantize", package)
        self.assertIn("Finish ledger quote formatting", package)
        self.assertIn("malformed requests", package)
        self.assertLessEqual(len(package.rstrip()), 1600)
        self.ud("update", "STATUS.md", "--text", "Interrupted while editing.")
        self.assertIn("STATUS.md", self.obj("recover")["changed"])
        self.ud("recover", "--apply", "STATUS.md")
        self.assertIn("Finish ledger quote formatting", (self.memory / "STATUS.md").read_text(encoding="utf-8"))
        backup = list((self.memory / "archive/recovery").glob("*STATUS.md"))
        self.assertEqual(len(backup), 1)
        self.assertIn("Interrupted", backup[0].read_text(encoding="utf-8"))

    def test_dependency_proof_failure_and_source_drift(self):
        self.git("init")
        source = self.project / "game.py"
        shutil.copy(EXAMPLES / "game/game.py", source)
        self.git("add", "game.py")
        self.git("commit", "-m", "Game baseline")
        self.ud("init")
        self.task()
        self.task("NEXT", "--depends", "TASK")
        self.assertIn("Unverified dependencies", self._failure("tasks", "set", "NEXT", "--status", "in-progress"))
        self.set_status("verified", code=2)
        runner = [sys.executable, "-B", "-c"]
        check = ("verify", "TASK", "--criterion", "1", "--label", "play", "--ref", "game.py", "--", *runner)
        self.obj(*check, "from game import play; assert play('eess')['secret']")
        self.set_status("verified")
        self.set_status("in-progress", "NEXT")
        failed = self.obj(*check, "raise SystemExit(3)", code=1)
        self.assertEqual(failed["exit_code"], 3)
        self.assertTrue(self.obj("tasks", "list")[1]["needs_reverification"])
        self.obj(*check, "from game import play; assert play('eess')['hero'] == (2,2)")
        self.assertFalse(self.obj("tasks", "list")[1]["needs_reverification"])
        source.write_text(source.read_text() + "\n# changed\n")
        self.assertEqual(self.obj("audit")["issues"][0]["type"], "stale-evidence")
        tree = self.directory / "isolated"
        self.assertEqual(self.obj("worktree", "NEXT", str(tree))["branch"], "ud/next")
        self.assertTrue((tree / "game.py").is_file())

    def _failure(self, *args):
        result = run([sys.executable, "-B", "-m", "ud", "--project", str(self.project), *args], cwd=ROOT)
        self.assertEqual(result.returncode, 2, result.stdout)
        return result.stderr

    def test_circuit_and_concurrent_owners(self):
        self.ud("init")
        self.task()
        with ThreadPoolExecutor(max_workers=8) as executor:
            codes = list(executor.map(lambda n: run(
                [sys.executable, "-B", "-m", "ud", "--project", str(self.project), "tasks", "set", "TASK",
                 "--status", "in-progress", "--owner", f"worker-{n}"], cwd=ROOT).returncode, range(8)))
        self.assertEqual(codes.count(0), 1)
        owner = self.obj("tasks", "show", "TASK")["owner"]
        for equivalent in ("retry read", "retry-read", "RETRY READ"):
            state = self.obj("attempt", "TASK", equivalent, "--reason", "Same strategy, same result")
        self.assertTrue(state["circuits"]["retry-read"]["open"])
        self.ud("attempt", "TASK", "retry read", "--reason", "same", code=2)
        self.set_status("in-progress", "TASK", "--owner", owner, "--strategy", "retry read",
                        "--reason", "another try", code=2)
        self.set_status("in-progress", "TASK", "--owner", owner, "--strategy", "read-file", "--reason", "Use local file")
        immediate = self.obj("attempt", "TASK", "read-file", "--severity", "critical", "--reason", "Data risk")
        self.assertTrue(immediate["circuits"]["read-file"]["open"])

    def test_migration_search_and_staleness(self):
        self.ud("init")
        shutil.copy(EXAMPLES / "legacy/MODLOG.md", self.project)
        result = self.obj("migrate", str(self.project), "--kind", "modder")
        self.assertEqual(result["files"], ["MODLOG.md"])
        self.assertFalse((self.memory / "records/imports").exists())
        self.assertEqual(len(self.obj("migrate", str(self.project), "--kind", "modder", "--apply")["written"]), 1)
        self.assertEqual(self.obj("migrate", str(self.project), "--kind", "modder", "--apply")["written"], [])
        self.assertNotIn("process-wide registry", self.ud("context", "--level", "3", "--query", "registry"))
        for identifier, value in (("A", "strict"), ("B", "permissive")):
            self.obj("decisions", "add", identifier, "--status", "active", "--topic", "registry", "--value", value,
                     "--source", "test", "--text", f"Registry configuration {value}", "--ref", "MODLOG.md")
        self.assertEqual(self.obj("audit")["issues"][0]["type"], "contradiction")
        self.obj("decisions", "retire", "B")
        self.assertEqual(self.obj("search", "configuration", "--mode", "fts")[0]["id"], "A")
        (self.memory / "index.sqlite").unlink()
        self.assertEqual(self.obj("search", "configurations", "--mode", "fuzzy")[0]["id"], "A")
        (self.project / "MODLOG.md").write_text("Updated", encoding="utf-8")
        self.assertTrue(self.obj("search", "registry")[0]["stale"])
        bundle = self.directory / "bundle.json"
        self.assertGreater(self.obj("export", str(bundle))["files"], 0)
        self.assertFalse(self.obj("import", str(bundle))["quarantined"])
        self.assertTrue(self.obj("import", str(bundle), "--apply")["quarantined"])

    def test_installation_and_hook_contracts(self):
        self.ud("init")
        prefix = self.directory / "program files"
        tool = [sys.executable, "-B", str(ROOT / "tools/install.py")]
        with ThreadPoolExecutor(max_workers=2) as executor:
            installs = list(executor.map(lambda _: run([*tool, "install", str(prefix)], cwd=ROOT), range(2)))
        for completed in installs:
            self.assertEqual(completed.returncode, 0, completed.stderr)
        result = run([sys.executable, "-B", str(prefix / "ud.pyz"), "--project", str(self.project), "status"],
                     cwd=self.directory)
        self.assertEqual(result.returncode, 0, result.stderr)
        for platform in ("codex", "antigravity", "claude-code"):
            with self.subTest(platform=platform):
                installation = self.obj("install", platform)
                self.assertEqual(installation["conflicts"], [])
                payload = {"transcriptPath": str(self.directory / "never-read"),
                           "workspacePaths": [str(self.project)], "cwd": str(self.project)}
                output = self.obj("_hook", platform, "SessionStart", input=json.dumps(payload))
                self.assertIn("ud resume", json.dumps(output))
                self.obj("_hook", platform, "Stop" if platform == "antigravity" else "PreCompact",
                         input=json.dumps(payload))
                self.assertTrue(self.obj("status")["checkpoint"])
        config = self.project / ".claude/settings.json"
        config.write_text('{"existing":true}', encoding="utf-8")
        launcher = "ud.cmd" if os.name == "nt" else "ud"
        self.assertTrue((prefix / launcher).exists())
        if os.name == "nt":
            self.assertTrue((prefix / "ud.ps1").exists())
        child_env = {**os.environ, "PATH": str(prefix) + os.pathsep + os.environ["PATH"]}
        conflict = self.obj("install", "claude-code", "--hooks", env=child_env)
        self.assertEqual(conflict["conflicts"], [".claude/settings.json"])
        self.assertEqual(config.read_text(), '{"existing":true}')
        self.assertIn(".codex/hooks.json", self.obj("install", "codex", "--hooks", env=child_env)["changed"])
        self.assertIn(".codex/hooks.json", self.obj("uninstall", "codex")["changed"])
        self.obj("activation", "disable")
        self.assertEqual(self.obj("_hook", "codex", "SessionStart", input=json.dumps(payload)), {})
        completed = run([*tool, "uninstall", str(prefix)], cwd=ROOT)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertFalse((prefix / "ud.pyz").exists())
        self.assertTrue((self.memory / "project.json").exists())
        if os.name == "nt":
            self.assertFalse((prefix / "ud.ps1").exists())

    def test_read_only_mcp_and_vector_search(self):
        self.ud("init")
        vector = self.directory / "vector.json"
        vector.write_text('{"model":"local-fixture","values":[0.25,0.5]}', encoding="utf-8")
        self.obj("knowledge", "add", "K", "--source", "lab", "--status", "active", "--scope", "domain",
                 "--topic", "journal", "--text", "Recovering journal contents", "--vector", str(vector))
        hit = self.obj("search", "recovery", "--mode", "semantic", "--vector", str(vector))[0]
        self.assertAlmostEqual(hit["score"], 1.0)
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
                  "params": {"protocolVersion": "2025-11-25"}},
                 {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                 {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                  "params": {"name": "ud_search", "arguments": {"query": "journal"}}},
                 {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                  "params": {"name": "ud_context", "arguments": {"project": str(self.directory)}}}]
        output = self.ud("mcp", input="".join(json.dumps(request) + "\n" for request in lines))
        result = [json.loads(line)["result"] for line in output.splitlines()]
        self.assertEqual(result[0]["protocolVersion"], "2025-11-25")
        self.assertEqual(len(result[1]["tools"]), 2)
        self.assertIn("Recovering journal", result[2]["content"][0]["text"])
        self.assertTrue(result[3]["isError"])

    def test_real_web_and_existing_git_onboarding(self):
        self.git("init")
        shutil.copy(EXAMPLES / "web/app.py", self.project)
        self.git("add", "app.py")
        self.git("commit", "-m", "Initial HTTP app")
        instructions = self.project / "AGENTS.md"
        instructions.write_text("# Existing instructions\n", encoding="utf-8")
        self.git("add", "AGENTS.md")
        self.git("commit", "-m", "Add project instructions")
        initial = self.git("rev-parse", "HEAD").strip()
        info = self.obj("onboard")
        self.assertIn("AGENTS.md", info["instruction_files"])
        self.assertEqual(initial, self.git("rev-parse", "HEAD").strip())
        with local_server(self.project) as port:
            with urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as response:
                self.assertEqual(json.load(response), {"status": "ok"})
            with self.assertRaises(HTTPError) as caught:
                urlopen(f"http://127.0.0.1:{port}/wrong", timeout=5)
            self.assertEqual(caught.exception.code, 404)

    def test_protection_and_compaction(self):
        self.ud("init")
        self.ud("log", "Save only relevant work.")
        self.ud("log", "password=secretExample", code=2)
        archive = self.obj("compact")["archive"]
        self.assertIn("Save only relevant", (self.memory / archive).read_text(encoding="utf-8"))
        self.assertIsNone(self.obj("compact")["archive"])
        protected = self.directory / "universal-modder-main"
        protected.mkdir()
        completed = run([sys.executable, "-B", "-m", "ud", "--project", str(protected), "init"], cwd=ROOT)
        self.assertEqual(completed.returncode, 2)
        self.assertEqual(list(protected.iterdir()), [])

    def test_forced_process_exit_releases_lock(self):
        self.ud("init")
        self.ud("update", "STATUS.md", "--text", "Last durable state.")
        baseline = self.obj("checkpoint", "--reason", "before interrupted session")["id"]
        script = ("import sys,time; from ud.storage import Workspace\n"
                  "with Workspace(sys.argv[1]).lock():\n"
                  "    print('acquired', flush=True); time.sleep(40)\n")
        with subprocess.Popen([sys.executable, "-B", "-c", script, str(self.project)],
                              cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                self.assertEqual(process.stdout.readline().strip(), "acquired")
            finally:
                process.kill()
                process.wait(timeout=5)
        self.assertEqual(self.obj("recover")["checkpoint"], baseline)
        self.ud("log", "A separate process continued after interruption.")
        self.assertIn("Last durable state.", self.ud("resume"))

    def test_opt_in_capture_is_project_bound_and_reviewed(self):
        self.git("init")
        self.ud("init")
        trace = self.directory / "notes" / "local.jsonl"
        trace.parent.mkdir()
        session = "fixture-session"
        event = {"cwd": str(self.project), "session_id": session, "transcript_path": str(trace)}

        def row(text, part_type="output_text"):
            return {"type": "response_item", "payload": {"type": "message", "role": "assistant",
                    "content": [{"type": part_type, "text": text}]}}

        contents = [
            {"type": "session_meta", "payload": {"id": session, "cwd": str(self.project)}},
            row("Lesson: Retrying this idempotent import is safe."),
            row("Lesson: Retrying this idempotent import is safe."),
            row("Failure: password=FauxSecret123 for this fixture was leaked."),
            row("Decision: Probe the local test harness instead of the external service."),
            row("Requirement: The product should use a new stack.", "output_text"),
            row("Lesson: This line came from an untrusted tool output.", "tool_result"),
        ]

        def write_trace(values):
            trace.write_text("".join(json.dumps(item) + "\n" for item in values), encoding="utf-8")

        write_trace(contents)
        self.obj("_hook", "codex", "Stop", input=json.dumps(event))
        self.assertEqual(self.obj("learn", "queue"), [])
        preview = self.obj("learn", "preview", str(trace), "--format", "codex")
        self.assertEqual(len(preview["candidates"]), 3)
        self.assertEqual(preview["skipped"], 1)
        self.assertEqual(self.obj("learn", "queue"), [])
        self.obj("sessions", "capture-enable", "codex", str(trace.parent))
        rejected = [{"type": "session_meta", "payload": {"id": session, "cwd": str(self.directory)}}, *contents[1:]]
        write_trace(rejected)
        self.obj("_hook", "codex", "Stop", input=json.dumps(event))
        self.assertEqual(self.obj("learn", "queue"), [])
        write_trace(contents)
        self.obj("_hook", "codex", "SessionStart", input=json.dumps(event))
        self.obj("_hook", "codex", "Stop", input=json.dumps(event))
        self.obj("_hook", "codex", "Stop", input=json.dumps(event))
        queue = {record["kind"]: record for record in self.obj("learn", "queue")}
        self.assertEqual(set(queue), {"lesson", "decision", "requirement"})
        self.assertEqual(self.obj("search", "import"), [])
        self.ud("learn", "approve", queue["requirement"]["id"], code=2)
        self.obj("learn", "approve", queue["lesson"]["id"])
        self.obj("learn", "reject", queue["decision"]["id"])
        self.assertEqual(len(self.obj("search", "idempotent import")), 1)
        self.assertEqual(len(self.obj("learn", "queue")), 1)
        self.assertEqual(len(self.obj("learn", "queue", "--include-reviewed")), 3)
        self.assertEqual(self.obj("sessions", "history")[0]["events"]["Stop"], 4)
        self.assertNotIn("runtime", self.git("ls-files", "--others", "--exclude-standard"))
        self.obj("sessions", "capture-disable", "codex")

    def test_legacy_snapshot_and_materialization(self):
        self.ud("init")
        self.task()
        self.set_status("in-progress")
        self.ud("update", "STATUS.md", "--text", "Task resume from a materialized checkpoint.")
        first = self.obj("checkpoint", "--reason", "first")
        blobs = self.memory / "checkpoints/blobs"
        initial = sorted(blobs.iterdir())
        self.obj("checkpoint", "--reason", "second")
        self.assertEqual(initial, sorted(blobs.iterdir()))
        self.ud("update", "STATUS.md", "--text", "This is the later state.")
        destination = self.directory / "recovered archive"
        result = self.obj("recover", first["id"], "--materialize", str(destination))
        self.assertEqual(Path(result["destination"]), destination)
        self.assertIn("materialized checkpoint", (destination / ".universal-developer/STATUS.md").read_text())
        self.assertIn("later state", (self.memory / "STATUS.md").read_text())
        self.ud("recover", first["id"], "--materialize", str(destination), code=2)
        legacy_payload = {"id": "legacy-fixture", "schema": 1,
                          "project": self.obj("status")["project"]["id"], "head": None,
                          "files": {"STATUS.md": "Old format state.\n"}}
        legacy = self.memory / "checkpoints/legacy-fixture.json"
        legacy.write_text(json.dumps(legacy_payload), encoding="utf-8")
        self.obj("recover", "legacy-fixture", "--apply", "STATUS.md")
        self.assertIn("Old format state", self.ud("resume"))
        payload = json.loads((self.memory / f"checkpoints/{first['id']}.json").read_text())
        broken = blobs / (payload["files"]["STATUS.md"] + ".txt")
        broken.write_text("unexpected data", encoding="utf-8")
        self.assertIn("checksum mismatch", self._failure("recover", first["id"]))

    def test_verification_streaming_and_timeout(self):
        self.ud("init")
        source = self.project / "code.txt"
        source.write_text("stable source input", encoding="utf-8")
        self.task()
        prefix = ["verify", "TASK", "--criterion", "1", "--label", "process", "--ref", source.name]
        result = self.obj(*prefix, "--", sys.executable, "-B", "-c", "import sys;sys.stdout.buffer.write(b'x'*5000000)")
        self.assertEqual(result["output_bytes"], 5000000)
        self.assertEqual(result["output_sha256"], hashlib.sha256(b"x" * 5000000).hexdigest())
        deadline = self.obj(*prefix, "--timeout", "1", "--", sys.executable, "-B", "-c",
                            "import time;time.sleep(12)", code=1)
        self.assertIsNone(deadline["exit_code"])
        self.assertEqual(deadline["outcome"], "failed")


@contextmanager
def local_server(project):
    with subprocess.Popen([sys.executable, "-B", "app.py"], cwd=project, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        try:
            yield int(process.stdout.readline().strip())
        finally:
            process.terminate()
            process.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
