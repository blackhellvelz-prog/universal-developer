"""Structured work, acceptance evidence and circuit breaker."""

import hashlib
import os
import re
import shutil
import subprocess
from threading import Thread
from time import monotonic

from .storage import Error, Workspace, checked_text, json_text, key, now, unique

OUTCOMES = ("planned", "in-progress", "implemented", "verified", "partially-verified",
            "not-verified", "blocked", "failed")
CLASSES = ("mandatory", "preference", "prohibition", "exception", "proposal", "assumption")
ROLES = ("orchestrator", "architect", "researcher", "developer", "debugger", "qa", "reviewer",
         "security-reviewer", "performance-engineer", "context-manager", "knowledge-manager",
         "asset-creator", "documentation-agent")
DOMAINS = ("gamedev", "modding", "web", "desktop", "mobile", "backend", "ai-ml", "automation",
           "assets", "migration")


def mode(complexity, risk, parallel, override=None):
    return override or ("autonomous" if parallel and complexity >= 3 else
                        "advanced" if risk >= 3 or complexity >= 3 else
                        "standard" if risk == 2 or complexity == 2 else "quick")


WORKFLOWS = {
    "quick": ("context", "implementation", "verification", "journal"),
    "standard": ("intake", "context", "reconnaissance", "requirements", "plan", "risk",
                 "implementation", "verification", "regression", "journal", "checkpoint"),
    "advanced": ("intake", "context", "reconnaissance", "requirements", "architecture", "plan",
                 "risk", "vertical slice", "implementation", "independent review", "regression",
                 "journal", "checkpoint"),
    "autonomous": ("intake", "context", "reconnaissance", "requirements", "architecture", "plan",
                   "risk", "vertical slice", "isolated assignments", "independent review", "integration",
                   "regression", "journal", "checkpoint"),
}


def add_record(ws, kind, identifier, text, **fields):
    if not text.strip():
        raise Error("A record needs non-empty text.")
    checked_text(text, 24000)
    record = dict(id=key(identifier), text=text, created=now(), **fields)
    with ws.lock():
        for group in ("requirements", "tasks"):
            for linked in record.get(group, []):
                ws.record(group, linked)
        if kind == "knowledge":
            for existing in ws.records(kind):
                if (existing["text"].strip() == text.strip() and
                    existing["scope"] == record["scope"] and existing["topic"] == record["topic"]):
                    raise Error(f"Equivalent knowledge exists as {existing['id']}.")
        return ws.put(kind, record)


TASK_LINKS = ("requirements", "decisions", "specs")


def applies(record, task_id):
    return not record.get("tasks") or task_id in record["tasks"]


def scoped_link(ws, group, identifier, task_id):
    record = ws.record(group, identifier)
    if not applies(record, task_id):
        raise Error(f"{group}/{record['id']} applies to {', '.join(record['tasks'])}, outside task {task_id}.")
    return record["id"]


def add_task(ws, args):
    if not args.title or not args.title.strip() or not args.criterion or any(not c.strip() for c in args.criterion):
        raise Error("Task requires a title and acceptance criteria.")
    task = {
        "id": key(args.id), "title": args.title, "criteria": args.criterion,
        "created": now(), "status": "planned", "priority": args.priority,
        "dependencies": list(dict.fromkeys(args.depends)), "history": [],
        "owner": None, "role": args.role, "specialization": args.specialization,
        "mode": mode(args.complexity, args.risk, args.parallel, args.mode),
    }
    with ws.lock():
        for dependency in task["dependencies"]:
            if dependency == task["id"]:
                raise Error("A task cannot depend on itself.")
            ws.record("tasks", dependency)
        for group in TASK_LINKS:
            task[group] = list(dict.fromkeys(scoped_link(ws, group, identifier, task["id"])
                                             for identifier in getattr(args, group[:-1])))
        return ws.put("tasks", task)


def fresh_proof(ws, task, evidence, stamp):
    passing = set()
    independent = set()
    required = task_digest(ws, task)
    latest = {}
    for item in sorted(evidence, key=lambda row: (row["created"], row["id"])):
        if item["task"] != task["id"]:
            continue
        if (not item["refs"] and item["stamp"] != stamp) or item["task_digest"] != required:
            continue
        if any(ws.stale(ref) for ref in item["refs"]):
            continue
        for criterion in item["criteria"]:
            latest[criterion, item["label"], item["reviewer"]] = item
    contradicted = {criterion for (criterion, _, _), item in latest.items() if item["outcome"] != "verified"}
    for (criterion, _, _), item in latest.items():
        if criterion in contradicted:
            continue
        passing.add(criterion)
        if item["reviewer"] and item["reviewer"] != task.get("implementation_owner"):
            independent.add(criterion)
    return passing, independent


def task_digest(ws, task):
    data = {name: task.get(name) for name in ("criteria", "requirements", "specs", "decisions", "dependencies")}
    for group in ("requirements", "specs", "decisions"):
        data[group] = [ws.record(group, identifier) for identifier in data[group] or []]
    return hashlib.sha256(json_text(data).encode()).hexdigest()


def blockers(tasks, task, verified=None, seen=None):
    seen = set() if seen is None else seen
    if task["id"] in seen:
        return [f"Dependency cycle at {task['id']}"]
    stack = seen | {task["id"]}
    missing = []
    for dependency in task["dependencies"]:
        other = tasks.get(dependency)
        if other is None or other["status"] != "verified" or (verified is not None and dependency not in verified):
            missing.append(dependency)
        elif other["dependencies"]:
            missing.extend(blockers(tasks, other, verified, stack))
    return list(dict.fromkeys(missing))


def task_queue(ws):
    tasks = {t["id"]: t for t in ws.records("tasks")}
    verified = verified_tasks(ws, tasks) if any(t["status"] == "verified" for t in tasks.values()) else set()
    attempts = {}
    for record in ws.records("attempts"):
        attempts.setdefault(record["task"], []).append(record)
    queue = []
    for task in sorted(tasks.values(), key=lambda row: (row["priority"], row["id"])):
        states = circuits(attempts.get(task["id"], []))
        strategy = task.get("strategy")
        blocked = blockers(tasks, task, verified)
        stopped = [name for name, state in states.items()
                   if state["open"] and (state["critical"] or strategy is None or name == strategy)]
        needs_reverification = task["status"] == "verified" and (task["id"] not in verified or bool(blocked))
        current = "not-verified" if needs_reverification else task["status"]
        queue.append({**task, "current_status": current, "blockers": blocked, "stopped_strategies": stopped,
                      "ready": not (blocked or stopped or task.get("owner")) and
                      current in {"planned", "in-progress", "not-verified", "failed"},
                      "needs_reverification": needs_reverification})
    return queue


def transition(ws, identifier, status, owner=None, reason=None, strategy=None, *, links=None):
    with ws.lock():
        task = ws.record("tasks", identifier)
        assigned = task.get("owner")
        if assigned and owner != assigned:
            raise Error("Supply the current owner's ID before changing a claimed task.")
        changes = {}
        for group, (operation, identifiers) in (links or {}).items():
            before = task.get(group, [])
            if operation == "remove":
                removed = {key(value) for value in identifiers}
                after = [value for value in before if value not in removed]
            else:
                selected = [scoped_link(ws, group, value, task["id"]) for value in identifiers]
                after = list(dict.fromkeys(before + selected if operation == "add" else selected))
            if before != after:
                task[group] = after
                changes[group] = {"from": before, "to": after}
        if status is None and not changes:
            return task
        if status == "in-progress":
            tasks = {t["id"]: t for t in ws.records("tasks")}
            verified = verified_tasks(ws, tasks) if task["dependencies"] else None
            blocked = blockers(tasks, task, verified)
            if blocked:
                raise Error("Unverified dependencies: " + ", ".join(blocked))
            previous = [a for a in ws.records("attempts") if a["task"] == identifier]
            states = circuits(previous)
            normalized = normalize_strategy(strategy) if strategy else None
            if any(state["critical"] for state in states.values()):
                raise Error("A critical attempt remains open. Record its resolution before restarting.")
            if any(state["open"] for state in states.values()) and (
                not normalized or not reason or states.get(normalized, {}).get("open")
            ):
                raise Error("Circuit breaker open. Provide a different strategy and a reason before continuing.")
            if owner:
                task["implementation_owner"] = owner
            if normalized:
                task["strategy"] = normalized
        if status == "verified":
            if task["dependencies"]:
                tasks = {t["id"]: t for t in ws.records("tasks")}
                if blockers(tasks, task, verified_tasks(ws, tasks)):
                    raise Error("Unverified task dependencies.")
            proof, independent = fresh_proof(ws, task, ws.records("evidence"), source_stamp(ws))
            target = set(range(1, len(task["criteria"]) + 1))
            if not target <= proof:
                raise Error("Missing current verification evidence for acceptance criteria.")
            if (task.get("role") == "reviewer" or task["priority"] == 1) and not target <= independent:
                raise Error("This task requires current evidence from an independent reviewer.")
        event = {"from": task["status"], "to": status or task["status"], "at": now(),
                 "reason": reason, "strategy": strategy}
        if changes:
            event["links"] = changes
        task.setdefault("history", []).append(event)
        if status:
            task["status"] = status
            task["owner"] = owner if status in {"in-progress", "implemented", "partially-verified"} else None
        return ws.put("tasks", task, exclusive=False)


def source_stamp(ws):
    # Record bytes only as hashes, including locally changed and untracked, nonignored source.
    result = ws.git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
    root = ws.git("rev-parse", "--show-prefix")
    if result is None or result.returncode or root is None or root.returncode or root.stdout.strip():
        return None
    names = {os.fsdecode(name) for name in result.stdout.split(b"\0") if name}
    fingerprint = hashlib.sha256()
    for name in sorted(names):
        if name.split("/", 1)[0] in {".universal-developer", ".agents", ".claude", ".codex", ".gemini", ".opencode"}:
            continue
        try:
            ref = ws.ref(name)
        except (Error, OSError):
            fingerprint.update(os.fsencode(name) + b"\0unavailable\0")
            continue
        fingerprint.update(os.fsencode(name) + b"\0" + ref["sha256"].encode() + b"\0")
    return fingerprint.hexdigest()


def verified_tasks(ws, tasks):
    current = source_stamp(ws)
    evidence = list(ws.records("evidence"))
    result = set()
    for identifier, task in tasks.items():
        if task["status"] != "verified":
            continue
        proof, independent = fresh_proof(ws, task, evidence, current)
        criteria = set(range(1, len(task["criteria"]) + 1))
        if criteria <= proof and ((task["priority"] != 1 and task.get("role") != "reviewer") or criteria <= independent):
            result.add(identifier)
    return result


def collect_check(command, directory, timeout, capture_output):
    """Hash the full byte stream and optionally keep a small output for the evidence record."""
    process = subprocess.Popen(command, cwd=directory, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    captured = []

    def consume():
        total = 0
        checksum = hashlib.sha256()
        retained = bytearray()
        try:
            with process.stdout as stream:
                while part := stream.read(65536):
                    checksum.update(part)
                    total += len(part)
                    if capture_output and total <= 8192:
                        retained.extend(part)
        except OSError:
            return
        output = None
        if capture_output and total <= 8192:
            try:
                output = checked_text(retained.decode("utf-8"), 8192)
            except (Error, UnicodeError):
                pass
        captured.append((total, checksum.hexdigest(), output))

    reader = Thread(target=consume, daemon=True)
    reader.start()
    deadline = monotonic() + timeout
    try:
        code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
        code = None
    reader.join(timeout=max(0.2, min(2, deadline - monotonic())))
    size, checksum, output = captured[0] if captured else (None, None, None)
    return code, size, checksum, output


def run_check(ws, args):
    ws.protect()
    if not args.check:
        raise Error("Specify an executable and arguments after --.")
    command = args.check
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        raise Error("Specify an executable after --.")
    executable = shutil.which(command[0])
    if executable is None or (os.name == "nt" and executable.lower().endswith((".cmd", ".bat", ".ps1"))):
        raise Error("Use an installed executable, such as python, with separate arguments.")
    task = ws.record("tasks", args.task)
    task_hash = task_digest(ws, task)
    checked_text(args.label, 200)
    if args.reviewer:
        key(args.reviewer)
    initial_refs = [ws.ref(path) for path in args.ref]
    if not args.criterion or any(c < 1 or c > len(task["criteria"]) for c in args.criterion):
        raise Error("Specify valid one-based acceptance criterion numbers.")
    before = source_stamp(ws)
    if before is None and not initial_refs:
        raise Error("Outside a Git project root, provide --ref for the relevant source files.")
    invoked = [executable, *command[1:]]
    checked_text(" ".join(invoked), 16000)
    code, output_bytes, output_hash, output = collect_check(invoked, ws.root, args.timeout,
                                                            args.capture_output)
    after = source_stamp(ws)
    current_task = ws.record("tasks", args.task)
    changed = before != after or any(ws.stale(ref) for ref in initial_refs) or task_hash != task_digest(ws, current_task)
    outcome = "not-verified" if changed or (code == 0 and output_hash is None) else "verified" if code == 0 else "failed"
    criteria = sorted(set(args.criterion))
    evidence = dict(id=unique(), task=task["id"], created=now(), criteria=criteria,
                    criterion_text={str(number): task["criteria"][number - 1] for number in criteria},
                    command=command, executed=invoked, cwd=".", timeout=args.timeout,
                    stamp=after, head=ws.head(), refs=initial_refs, exit_code=code, outcome=outcome,
                    task_digest=task_hash, label=args.label, reviewer=args.reviewer,
                    output_bytes=output_bytes, output_sha256=output_hash)
    if args.capture_output:
        evidence["output"] = output
    with ws.lock():
        return ws.put("evidence", evidence)


def circuits(records):
    result = {}
    for row in sorted(records, key=lambda r: r["sequence"]):
        state = result.setdefault(row["strategy"], {"count": 0, "open": False, "critical": False})
        if row["severity"] == "reset":
            state.update(count=0, open=False, critical=False)
        else:
            state["count"] += 1
            state["critical"] = state["critical"] or row["severity"] == "critical"
            state["open"] = state["critical"] or state["count"] >= 3
    return result


def normalize_strategy(strategy):
    return key(re.sub(r"[^\w]+", "-", strategy.casefold(), flags=re.ASCII).strip("-"))


def attempt(ws, task, strategy, reason, severity):
    strategy = normalize_strategy(strategy)
    checked_text(reason, 4000)
    if not reason.strip():
        raise Error("Record the reason for the attempt or reset.")
    with ws.lock():
        ws.record("tasks", task)
        records = [r for r in ws.records("attempts") if r["task"] == task]
        state = circuits(records).get(strategy, {"open": False})
        if state["open"] and severity != "reset":
            raise Error("This strategy is stopped. Investigate and use a genuinely different strategy.")
        index = len(records) + 1
        if index > 999999:
            raise Error("Attempt log is full.")
        record = {"id": f"{unique()}-{index:06d}", "task": task, "strategy": strategy,
                  "reason": reason, "severity": severity, "created": now(), "sequence": index}
        ws.put("attempts", record)
        return {"attempt": record, "circuits": circuits([*records, record])}


def audit(ws):
    issues = []
    groups = {}
    for kind in ("requirements", "decisions", "knowledge", "specs"):
        for row in ws.records(kind):
            if row.get("status") in {"retired", "superseded", "proposed"}:
                continue
            if row.get("classification") in {"proposal", "assumption"}:
                continue
            topic = row.get("topic")
            if topic and row.get("value") is not None:
                grouping = (topic.casefold(), row.get("scope", "project"))
                groups.setdefault(grouping, []).append((kind, row))
            for ref in row.get("refs", []):
                if ws.stale(ref):
                    issues.append({"type": "stale", "id": row["id"], "path": ref["path"]})
    for (topic, _), rows in groups.items():
        for offset, (kind, left) in enumerate(rows):
            left_tasks = set(left.get("tasks", []))
            for other_kind, right in rows[offset + 1:]:
                right_tasks = set(right.get("tasks", []))
                if left_tasks and right_tasks and not left_tasks & right_tasks:
                    continue
                if left["value"].strip().casefold() != right["value"].strip().casefold():
                    issues.append({"type": "contradiction", "kind": kind, "topic": topic,
                                   "ids": [left["id"], right["id"]], "kinds": [kind, other_kind]})
    for task in task_queue(ws):
        for group in TASK_LINKS:
            for identifier in task.get(group, []):
                record = ws.record(group, identifier)
                if not applies(record, task["id"]):
                    issues.append({"type": "task-scope-conflict", "task": task["id"], "kind": group,
                                   "id": record["id"], "tasks": record["tasks"]})
        if task["needs_reverification"]:
            issues.append({"type": "stale-evidence", "id": task["id"]})
        for strategy in task["stopped_strategies"]:
            issues.append({"type": "open-circuit", "id": task["id"], "strategy": strategy})
        for blocker in task["blockers"]:
            if blocker.startswith("Dependency cycle"):
                issues.append({"type": "dependency-cycle", "id": task["id"], "detail": blocker})
    return {"issues": issues, "count": len(issues)}


def worktree(ws, identifier, destination):
    task = ws.record("tasks", identifier)
    path = destination.absolute()
    if path.exists() or path.parent.resolve(strict=True) != ws.root.parent:
        raise Error("Select a new sibling directory for the isolated worktree.")
    if not ws.head():
        raise Error("Worktree creation needs a committed Git revision.")
    sibling = Workspace(path.parent)
    sibling.protect()
    if path.name.casefold().startswith("universal-modder"):
        raise Error("Universal Modder directories are protected.")
    branch = "ud/" + task["id"].lower()
    with ws.lock():
        result = ws.git("worktree", "add", "-b", branch, str(path), "HEAD")
        if result is None or result.returncode:
            raise Error("Git worktree creation failed. Check that the task branch and directory are available.")
    return {"branch": branch, "path": str(path), "head": ws.head()}
