"""Compare offline context recovery across two UD packages on the same fixture."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
from time import perf_counter


TASK = "CACHE-PROD"
REQUIRED = {
    "task": "Task CACHE-PROD",
    "criterion": "Journal reload preserves exact line endings.",
    "global_requirement": "Canonical headers use UTF-8.",
    "scoped_requirement": "Preserve the original bytes at \u03bb boundaries.",
}
RELATED = {
    "decision": "Keep the append-only records in their original order.",
    "spec_summary": "Copy the original record before diagnostics.",
    "known_failure": "A previous conversion dropped carriage returns.",
    "knowledge_linked_without_query_overlap": "Line ending provenance belongs to the source bytes.",
    "archive_navigation": ".universal-developer/DEVLOG.md",
}
EXCLUDED = {
    "foreign_task_body": "Foreign fixture policy may discard its private sample.",
    "retired_decision_body": "Retired experiment converted all line endings.",
}


def sha_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def invoke(artifact, project, *args, payload=None, check=True):
    command = [sys.executable, "-B", str(artifact)]
    if project:
        command.extend(["--project", str(project)])
    command.extend(args)
    incoming = json.dumps(payload).encode("utf-8") if payload is not None else None
    start = perf_counter()
    result = subprocess.run(command, input=incoming, capture_output=True, timeout=30,
                            env={**os.environ, "PYTHONIOENCODING": "utf-8"}, check=check)
    return result, round((perf_counter() - start) * 1000, 3)


def seed(artifact, project, budget):
    project.mkdir()

    def ud(*args):
        return invoke(artifact, project, *args)[0].stdout

    ud("init", "--name", "Controlled recovery fixture")
    (project / "timeline.txt").write_bytes(b"Line one.\r\nLine two.\r\n")
    ud("tasks", "add", TASK, "--title", "Cache retry policy", "--criterion", REQUIRED["criterion"])
    ud("tasks", "add", "CACHE-LAB", "--title", "Cache retry policy fixture", "--criterion", "Use sample data.")
    ud("requirements", "add", "UTF8-RULE", "--text", REQUIRED["global_requirement"],
       "--source", "Synthetic fixture", "--classification", "mandatory", "--status", "active")
    ud("requirements", "add", "BYTE-RULE", "--text", REQUIRED["scoped_requirement"],
       "--source", "Synthetic fixture", "--classification", "mandatory", "--status", "active", "--task", TASK)
    ud("decisions", "add", "KEEP-ORDER", "--text", RELATED["decision"], "--source", "Synthetic fixture",
       "--status", "active", "--task", TASK)
    ud("decisions", "add", "OLD-NORMALIZE", "--text", EXCLUDED["retired_decision_body"],
       "--source", "Synthetic fixture", "--status", "active", "--task", TASK)
    ud("decisions", "retire", "OLD-NORMALIZE")
    ud("decisions", "add", "LAB-ONLY", "--text", "Cache retry policy. " + EXCLUDED["foreign_task_body"],
       "--source", "Synthetic fixture", "--status", "active", "--task", "CACHE-LAB")
    ud("specs", "add", "COPY-FIRST", "--text", RELATED["spec_summary"], "--source", "Synthetic fixture",
       "--status", "active", "--task", TASK, "--goal", "Observe preserved originals.",
       "--constraints", "Keep source files immutable.", "--behavior", "Use a separate destination.",
       "--criterion", "The output matches its source.", "--requirement", "BYTE-RULE")
    ud("knowledge", "add", "PROVENANCE", "--text", RELATED["knowledge_linked_without_query_overlap"],
       "--source", "Synthetic fixture", "--status", "active", "--task", TASK, "--requirement", "BYTE-RULE",
       "--ref", "timeline.txt")
    ud("tasks", "set", TASK, "--status", "in-progress", "--requirement", "BYTE-RULE",
       "--decision", "KEEP-ORDER", "--spec", "COPY-FIRST")
    ud("tasks", "set", TASK, "--status", "in-progress", "--decision", "OLD-NORMALIZE")
    ud("attempt", TASK, "normalize", "--reason", RELATED["known_failure"])
    ud("update", "HANDOFF.md", "--text", "Open earlier evidence before making a change.")
    ud("log", "Archive fixture: the acceptance trace retained both original carriage returns.")
    ud("compact")
    config = project / ".universal-developer/project.json"
    state = json.loads(config.read_text(encoding="utf-8"))
    state["context_budget"] = budget
    config.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def measure_packet(packet):
    matched = {name: marker in packet for name, marker in REQUIRED.items()}
    return {
        "characters": len(packet),
        "utf8_bytes": len(packet.encode("utf-8")),
        "required_found": sum(matched.values()),
        "required_total": len(matched),
        "required": matched,
        "related": {name: marker in packet for name, marker in RELATED.items()},
        "excluded_bodies_absent": {name: marker not in packet for name, marker in EXCLUDED.items()},
        "retirement_status_visible": "OLD-NORMALIZE [retired, historical]" in packet,
        "incomplete_notice": "Incomplete context." in packet,
    }


def hook_message(stdout):
    response = json.loads(stdout)
    specific = response.get("hookSpecificOutput", {})
    if "additionalContext" in specific:
        return specific["additionalContext"]
    for step in response.get("injectSteps", []):
        if "userMessage" in step:
            return step["userMessage"]
        if "systemMessage" in step:
            return step["systemMessage"]["systemMessage"]
    return ""


def hook_packet(message):
    """Distinguish the legacy instruction pointer from the delivered data string."""
    lines = message.splitlines()
    if len(lines) == 2:
        try:
            packet = json.loads(lines[-1])
        except json.JSONDecodeError:
            return ""
        if isinstance(packet, str):
            return packet
    return ""


def hook_payload(host, project, index, boundary="startup"):
    session = f"measurement-{host}-{index}"
    if host == "codex":
        return {"cwd": str(project), "session_id": session, "source": boundary}
    return {"workspacePaths": [str(project)], "conversationId": session}


def fingerprint(project):
    return {path.relative_to(project).as_posix(): sha_file(path)
            for path in sorted(project.rglob("*")) if path.is_file()}


def observe(artifact, project, name, budget, index):
    if name == "resume":
        result, elapsed = invoke(artifact, project, "resume", "--task", TASK, "--budget", str(budget))
        packet = result.stdout.decode("utf-8").replace("\r\n", "\n").removesuffix("\n")
        extra = {}
    else:
        result, elapsed = invoke(artifact, project, "_hook", name, "SessionStart",
                                 payload=hook_payload(name, project, index))
        message = hook_message(result.stdout)
        packet = hook_packet(message)
        extra = {"message_utf8_bytes": len(message.encode("utf-8")),
                 "message_characters": len(message), "pointer_only": bool(message) and not packet}
    return {"elapsed_ms": elapsed, "stdout_wire_bytes": len(result.stdout),
            "stderr_wire_bytes": len(result.stderr), "packet": measure_packet(packet), **extra}


def benchmark(directory, baseline, candidate, repeats, budget):
    packages = {"baseline": baseline, "candidate": candidate}
    with tempfile.TemporaryDirectory(dir=directory, prefix="ud-continuity-benchmark-") as temporary:
        root = Path(temporary)
        original = root / "template"
        seed(baseline, original, budget)
        projects = {label: root / label for label in packages}
        original_hashes = fingerprint(original)
        for project in projects.values():
            shutil.copytree(original, project)
            if fingerprint(project) != original_hashes:
                raise ValueError("The cloned fixture differs from its template.")
        results = {label: {} for label in packages}
        for name in ("resume", "codex", "antigravity"):
            rows = {label: [] for label in packages}
            for index in range(repeats):
                order = ("baseline", "candidate") if index % 2 == 0 else ("candidate", "baseline")
                for label in order:
                    rows[label].append(observe(packages[label], projects[label], name, budget, index))
            for label, samples in rows.items():
                times = [sample["elapsed_ms"] for sample in samples]
                results[label][name] = {
                    "median_ms": round(statistics.median(times), 3),
                    "sample_ms": times,
                    **{key: value for key, value in samples[-1].items() if key != "elapsed_ms"},
                }
        return {
            "evidence_level": "Synthetic, automated CLI and hook stdout only",
            "python": platform.python_version(),
            "operating_system": platform.platform(),
            "context_budget_characters": budget,
            "hook_budget_configuration": "Both fixtures set context_budget. A pointer-only hook has no packet to budget.",
            "repeats": repeats,
            "measurement": "Wall time of a new CLI process. Alternating order on one host with identical cloned source and memory.",
            "counts": "Logical Unicode characters, UTF-8 bytes and raw stdout bytes. No token estimates.",
            "model_token_or_quota_measurement": None,
            "native_client_delivery_observed": False,
            "model_application_observed": False,
            "fixture_file_sha256": original_hashes,
            "packages": {label: {"version": invoke(artifact, None, "--version")[0].stdout.decode("utf-8").strip(),
                                 "sha256": sha_file(artifact), "results": results[label]}
                         for label, artifact in packages.items()},
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--repeats", type=int, default=7, choices=range(3, 31), metavar="3..30")
    parser.add_argument("--budget", type=int, default=6000, choices=range(512, 12001), metavar="512..12000")
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    result = benchmark(args.directory.resolve(), args.baseline.resolve(strict=True),
                       args.candidate.resolve(strict=True), args.repeats, args.budget)
    text = json.dumps(result, ensure_ascii=True, indent=2) + "\n"
    variant = args.directory / f"continuity-{args.budget}.json"
    variant.write_text(text, encoding="utf-8", newline="")
    print(text, end="")


if __name__ == "__main__":
    main()
