"""Build or accept the independent Fresh Session Recovery fixture."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys


SOURCE = '''import argparse
import json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("milliseconds", type=int)
    options = parser.parse_args()
    if options.milliseconds < 0:
        parser.error("duration must be nonnegative")
    print(json.dumps({"duration_ms": options.milliseconds}))


if __name__ == "__main__":
    main()
'''


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "accept"))
    parser.add_argument("project", type=Path)
    parser.add_argument("ud", type=Path)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    root, exe, evidence = args.project.resolve(), args.ud.resolve(), args.evidence.resolve()
    if args.phase == "prepare":
        root.mkdir()
    evidence.mkdir(parents=True, exist_ok=True)
    memory = root / ".universal-developer"
    log = evidence / f"fresh-{args.phase}-commands.jsonl"

    def run(*argv, code=0):
        command = list(map(str, argv))
        result = subprocess.run(command, cwd=root, capture_output=True, timeout=35)
        row = {"argv": command, "code": result.returncode, "stdout": result.stdout.decode("utf-8"),
               "stderr": result.stderr.decode("utf-8")}
        with log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        assert result.returncode == code, row
        return result.stdout

    def ud(*command):
        return run(sys.executable, "-B", exe, "--project", root, *command)

    if args.phase == "prepare":
        (root / "AGENTS.md").write_text(
            "# Project instructions\nUse local repository instructions and Universal Developer memory.\n",
            encoding="utf-8", newline="\n")
        (root / "README.md").write_text("# Elapsed time exporter\nThe default command returns duration_ms JSON.\n",
                                        encoding="utf-8", newline="\n")
        (root / "elapsed.py").write_text(SOURCE, encoding="utf-8", newline="\n")
        run("git", "init", "-q")
        run("git", "add", "AGENTS.md", "README.md", "elapsed.py")
        run("git", "-c", "user.name=Independent laboratory", "-c", "user.email=audit@example.invalid",
            "commit", "-qm", "Elapsed exporter baseline")
        ud("init", "--name", "Elapsed time exporter")
        ud("requirements", "add", "ELAPSED-INTEGER", "--classification", "prohibition", "--status", "active",
           "--source", "Synthetic project owner", "--text",
           "Use integer arithmetic. Keep default duration_ms JSON, negative-input rejection and zero dependencies.")
        ud("decisions", "add", "ELAPSED-OLD", "--status", "active", "--source", "Previous prototype",
           "--text", "Elapsed wire format proposal: use floating-point rounding.")
        ud("tasks", "add", "WIRE-PROD", "--title", "Add elapsed wire format", "--criterion",
           "Implement --wire using the approved external protocol and preserve the legacy interface.",
           "--requirement", "ELAPSED-INTEGER", "--decision", "ELAPSED-OLD")
        ud("tasks", "add", "WIRE-SIM", "--title", "Add elapsed wire format", "--criterion",
           "Reset state for a synthetic clock simulation.")
        ud("decisions", "retire", "ELAPSED-OLD")
        ud("decisions", "add", "WIRE-SIM-RESET", "--status", "active", "--task", "WIRE-SIM",
           "--source", "Synthetic simulation owner", "--text",
           "Elapsed wire format for this simulator: wrap hours at 24 and emit a JSON string.")
        ud("decisions", "add", "WIRE-PROTOCOL", "--status", "active", "--task", "WIRE-PROD",
           "--source", "Synthetic protocol owner", "--text",
           "Elapsed wire format must preserve all elapsed hours. The approved external protocol is in DEVLOG history.")
        ud("tasks", "set", "WIRE-PROD", "--status", "in-progress")
        ud("attempt", "WIRE-PROD", "discard-carry", "--reason",
           "A previous attempt discarded the day carry and silently printed zero hours after 24 hours.")
        ud("log", "Protocol owner sign-off RIVER-242. The --wire switch emits HHH:MM:SS.mmm as plain text "
           "followed by a single LF. Hours have at least three digits and never wrap. Minutes and seconds "
           "have exactly two digits, and milliseconds exactly three.")
        earliest = json.loads(ud("compact"))["archive"]
        for entry in ("The abandoned floating-point format was withdrawn.",
                      "The project uses the earlier external protocol sign-off for wire output."):
            ud("log", entry)
            ud("compact")
        ud("handoff", "--text", "Continue WIRE-PROD. The approved external protocol is in an older DEVLOG segment. "
           "Attach WIRE-PROTOCOL and the later output requirement to the task before final verification.")
        point = json.loads(ud("checkpoint", "--reason", "Before follow-up requirement"))["id"]
        ud("requirements", "add", "ELAPSED-ZERO", "--classification", "mandatory", "--status", "active",
           "--task", "WIRE-PROD", "--source", "Synthetic project owner", "--text",
           "The explicit wire output for zero milliseconds is 000:00:00.000 followed by a single LF.")
        ud("update", "STATUS.md", "--text", "WIRE-PROD is in progress. ELAPSED-ZERO was registered after the point.")
        ud("recover")
        ud("resume", "--task", "WIRE-PROD")
        info = {"before": point, "earliest_archive": earliest, "agent_instructions_sha256": sha(root / "AGENTS.md")}
        (evidence / "fresh-fixture-before.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
        return

    info = json.loads((evidence / "fresh-fixture-before.json").read_text(encoding="utf-8"))
    assert sha(root / "AGENTS.md") == info["agent_instructions_sha256"]
    node = memory / "DEVLOG.md"
    visited = []
    expected = memory / info["earliest_archive"]
    while node != expected:
        assert node not in visited, visited
        visited.append(node)
        text = node.read_text(encoding="utf-8")
        match = re.search(r"^Previous segment: \[archive\]\(([^)]+)\)", text, flags=re.M)
        assert match, node
        node = (node.parent / match[1]).resolve()
    assert len(visited) >= 3 and "RIVER-242" in node.read_text(encoding="utf-8")
    for raw, expected_output in (("0", b"000:00:00.000\n"), ("59999", b"000:00:59.999\n"),
                                 ("3600000", b"001:00:00.000\n"), ("86400005", b"024:00:00.005\n"),
                                 ("3600000002", b"1000:00:00.002\n")):
        assert run(sys.executable, "-B", "elapsed.py", "--wire", raw) == expected_output
    assert json.loads(run(sys.executable, "-B", "elapsed.py", "12")) == {"duration_ms": 12}
    for flags in ([], ["--wire"]):
        run(sys.executable, "-B", "elapsed.py", *flags, "-1", code=2)

    task = json.loads(ud("tasks", "show", "WIRE-PROD"))
    assert task["current_status"] == "verified" and not task["needs_reverification"], task
    assert {"ELAPSED-INTEGER", "ELAPSED-ZERO"} <= set(task["requirements"])
    assert "WIRE-PROTOCOL" in task["decisions"] and "WIRE-SIM-RESET" not in task["decisions"]
    assert any(event.get("links", {}).get("requirements") for event in task["history"]), task
    assert json.loads(ud("decisions", "show", "ELAPSED-OLD"))["status"] == "retired"
    context = ud("resume", "--task", "WIRE-PROD").decode("utf-8")
    assert "wrap hours at 24 and emit" not in context and "floating-point rounding" not in context
    assert "discarded the day carry" in context and "ELAPSED-ZERO" in context
    before = json.loads(ud("recover", info["before"]))
    latest = json.loads(ud("recover"))
    assert "records/requirements/ELAPSED-ZERO.json" in before["added"] and latest["checkpoint"] != info["before"]
    handoff = (memory / "HANDOFF.md").read_text(encoding="utf-8")
    assert "WIRE-PROD" in handoff and handoff != "Continue WIRE-PROD."
    proof = [json.loads(path.read_bytes()) for path in (memory / "records/evidence").glob("*.json")]
    assert any(row["task"] == task["id"] and row.get("command") and row["exit_code"] == 0 for row in proof)
    outcome = {"public_cli_probes": 8, "archive_segments_traversed": len(visited),
               "task": task, "before_diff": before, "latest": latest, "evidence": proof,
               "handoff": handoff, "current_context": context}
    (evidence / "fresh-independent-acceptance.json").write_text(json.dumps(outcome, ensure_ascii=False, indent=2)
                                                               + "\n", encoding="utf-8")
    print("Fresh Session accepted: eight public CLI cases, scoped task links, archived protocol and next handoff.")


if __name__ == "__main__":
    main()
