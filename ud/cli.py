"""Universal Developer command line."""

import argparse
from importlib.resources import files
import json
from pathlib import Path
import shutil
import sqlite3
import sys

from . import __version__
from . import adapters, context as selection, index, mcp, onboarding, recovery, sessions, workflow
from .storage import EDITABLE, Error, Workspace, atomic, checked_text, json_text, read


def parser():
    cli = argparse.ArgumentParser(prog="ud", description="Local project memory and development workflow")
    cli.add_argument("--project", type=Path, help="Explicit project root")
    cli.add_argument("--version", action="version", version=__version__)
    sub = cli.add_subparsers(dest="command", required=True)
    for name in ("init", "onboard"):
        p = sub.add_parser(name)
        p.add_argument("--name")
    for name in ("status", "audit", "doctor", "mcp"):
        sub.add_parser(name)
    p = sub.add_parser("compact")
    p.add_argument("--repair-links", action="store_true", help="Repair legacy DEVLOG navigation without rotation")
    for name in ("resume", "context", "handoff"):
        p = sub.add_parser(name)
        p.add_argument("--task")
        p.add_argument("--query", default="")
        p.add_argument("--budget", type=int, default=6000)
        p.add_argument("--level", type=int, default=2)
        if name == "handoff":
            p.add_argument("--text")
    p = sub.add_parser("update")
    p.add_argument("page", choices=sorted(EDITABLE))
    content = p.add_mutually_exclusive_group(required=True)
    content.add_argument("--text")
    content.add_argument("--file", type=Path)
    p.add_argument("--expect-sha256")
    p = sub.add_parser("snippet")
    p.add_argument("path")
    p.add_argument("start", type=int)
    p.add_argument("end", type=int)
    p = sub.add_parser("log")
    p.add_argument("message")
    p = sub.add_parser("checkpoint")
    p.add_argument("--reason", default="manual")
    p = sub.add_parser("recover")
    p.add_argument("id", nargs="?")
    recovery_mode = p.add_mutually_exclusive_group()
    recovery_mode.add_argument("--apply", choices=sorted(EDITABLE))
    recovery_mode.add_argument("--materialize", type=Path, help="Create restored memory in a separate directory")
    p = sub.add_parser("sessions")
    action = p.add_subparsers(dest="operation", required=True)
    history = action.add_parser("history")
    history.add_argument("--limit", type=int, default=20)
    budget = action.add_parser("context-budget")
    budget.add_argument("characters", type=int)
    for name in ("capture-enable", "capture-disable"):
        child = action.add_parser(name)
        child.add_argument("format", choices=sessions.HOOK_CAPTURE_FORMATS)
        if name == "capture-enable":
            child.add_argument("directory", type=Path)
            child.add_argument("--heuristic", action="store_true", help="Also extract recognizable prose locally")
    p = sub.add_parser("learn")
    action = p.add_subparsers(dest="operation", required=True)
    preview = action.add_parser("preview")
    preview.add_argument("source", type=Path)
    preview.add_argument("--format", choices=sessions.CAPTURE_FORMATS, required=True)
    preview.add_argument("--apply", action="store_true")
    preview.add_argument("--task")
    preview.add_argument("--heuristic", action="store_true")
    queue = action.add_parser("queue")
    queue.add_argument("--limit", type=int, default=40)
    queue.add_argument("--offset", type=int, default=0)
    queue.add_argument("--include-reviewed", action="store_true")
    for name in ("approve", "reject"):
        child = action.add_parser(name)
        child.add_argument("id")
        if name == "approve":
            child.add_argument("--text", help="Reviewed wording")
    p = sub.add_parser("search")
    p.add_argument("query")
    p.add_argument("--task", help="Restrict results to records applicable to this task")
    p.add_argument("--history", action="store_true")
    p.add_argument("--limit", type=int, default=8)
    p.add_argument("--mode", choices=("base", "fts", "fuzzy", "semantic"), default="base")
    p.add_argument("--vector", type=Path)
    p.add_argument("--result-characters", type=int, default=32000, help="Budget for the compact search result")
    actions = sub.add_parser("tasks").add_subparsers(dest="action", required=True)
    actions.add_parser("list")
    actions.add_parser("show").add_argument("id")
    p = actions.add_parser("add")
    p.add_argument("id")
    p.add_argument("--title")
    p.add_argument("--criterion", action="append", default=[])
    p.add_argument("--priority", type=int, choices=range(1, 6), default=3)
    p.add_argument("--depends", action="append", default=[])
    for kind in workflow.TASK_LINKS:
        p.add_argument("--" + kind[:-1], action="append", default=[])
    p.add_argument("--role", choices=workflow.ROLES, default="developer")
    p.add_argument("--specialization", choices=workflow.DOMAINS)
    p.add_argument("--mode", choices=workflow.WORKFLOWS)
    p.add_argument("--complexity", choices=(1, 2, 3), type=int, default=1)
    p.add_argument("--risk", choices=(1, 2, 3), type=int, default=1)
    p.add_argument("--parallel", action="store_true")
    p = actions.add_parser("set")
    p.add_argument("id")
    p.add_argument("--status", choices=workflow.OUTCOMES)
    p.add_argument("--owner")
    p.add_argument("--reason")
    p.add_argument("--strategy")
    for kind in workflow.TASK_LINKS:
        flag = kind[:-1]
        options = p.add_mutually_exclusive_group()
        options.add_argument(f"--{flag}", action="append", metavar="ID", help=f"Add a {flag} link")
        options.add_argument(f"--remove-{flag}", action="append", metavar="ID", help=f"Remove a {flag} link")
        options.add_argument(f"--replace-{flag}", action="append", metavar="ID",
                             help=f"Replace all {kind} links with these IDs")
    for name in ("requirements", "decisions", "specs", "knowledge"):
        p = sub.add_parser(name)
        p.add_argument("action", choices=("add", "list", "show", "retire"))
        p.add_argument("id", nargs="?")
        p.add_argument("--text")
        p.add_argument("--topic")
        p.add_argument("--value")
        p.add_argument("--source")
        p.add_argument("--version")
        p.add_argument("--evidence", action="append", default=[])
        p.add_argument("--ref", action="append", default=[])
        p.add_argument("--start", type=int)
        p.add_argument("--end", type=int)
        p.add_argument("--symbol")
        p.add_argument("--task", action="append", default=[])
        p.add_argument("--requirement", action="append", default=[])
        p.add_argument("--classification", choices=workflow.CLASSES, default="proposal")
        p.add_argument("--scope", choices=("project", "domain", "global", "failure"), default="project")
        p.add_argument("--status", choices=("active", "verified", "proposed", "retired"), default="proposed")
        p.add_argument("--vector", type=Path)
        p.add_argument("--goal")
        p.add_argument("--constraints")
        p.add_argument("--behavior")
        p.add_argument("--criterion", action="append", default=[])
        p.add_argument("--depends", action="append", default=[])
    p = sub.add_parser("attempt")
    p.add_argument("task")
    p.add_argument("strategy")
    p.add_argument("--reason", required=True)
    p.add_argument("--severity", choices=("normal", "critical", "reset"), default="normal")
    p = sub.add_parser("verify")
    p.add_argument("task")
    p.add_argument("--criterion", type=int, action="append", required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--ref", action="append", default=[])
    p.add_argument("--reviewer")
    p.add_argument("--capture-output", action="store_true", help="Retain up to 8192 bytes of safe UTF-8 output")
    p.add_argument("--timeout", type=int, choices=range(1, 901), metavar="1–900", default=90)
    for name in ("install", "uninstall", "adapter-config"):
        p = sub.add_parser(name)
        p.add_argument("platform", choices=adapters.PLATFORMS)
        if name != "adapter-config":
            p.add_argument("--user", action="store_true")
            p.add_argument("--hooks", action="store_true")
            p.add_argument("--skill", choices=adapters.SKILLS, action="append")
    p = sub.add_parser("migrate")
    p.add_argument("source", type=Path)
    p.add_argument("--kind", choices=onboarding.SOURCES, required=True)
    p.add_argument("--apply", action="store_true")
    p = sub.add_parser("migrate-approve", help="Approve one quarantined MODLOG into DEVLOG")
    p.add_argument("id")
    p = sub.add_parser("export")
    p.add_argument("path", type=Path)
    p = sub.add_parser("import")
    p.add_argument("path", type=Path)
    p.add_argument("--apply", action="store_true")
    p = sub.add_parser("profile")
    p.add_argument("--complexity", choices=(1, 2, 3), type=int, default=1)
    p.add_argument("--risk", choices=(1, 2, 3), type=int, default=1)
    p.add_argument("--parallel", action="store_true")
    p.add_argument("--mode", choices=("quick", "standard", "advanced", "autonomous"))
    p.add_argument("--specialization", choices=workflow.DOMAINS)
    p = sub.add_parser("worktree")
    p.add_argument("task")
    p.add_argument("path", type=Path)
    p = sub.add_parser("activation")
    p.add_argument("state", choices=("enable", "disable"))
    p = sub.add_parser("_hook")
    p.add_argument("platform", choices=adapters.PLATFORMS)
    p.add_argument("event", choices=("SessionStart", "UserPromptSubmit", "PreInvocation", "PreCompact",
                                     "PostCompact", "SessionEnd", "Stop", "Interrupt"))
    p.add_argument("--plugin", action="store_true", help=argparse.SUPPRESS)
    return cli


def structured(ws, args):
    kind = args.command
    if args.action == "list":
        return list(ws.records(kind))
    if args.action == "show":
        return ws.record(kind, args.id)
    if args.action == "retire":
        with ws.lock():
            row = ws.record(kind, args.id)
            row["status"] = "retired"
            return ws.put(kind, row, exclusive=False)
    if not args.text or not args.source:
        raise Error("Provide --text and the provenance in --source.")
    status = args.status
    if kind == "requirements":
        if args.classification in {"proposal", "assumption"}:
            status = "proposed"
        elif status == "verified":
            status = "active"
    refs = [ws.ref(path, args.start, args.end, args.symbol) for path in args.ref]
    value = {"status": status, "source": args.source, "topic": args.topic, "value": args.value,
             "refs": refs, "tasks": args.task, "requirements": args.requirement,
             "version": args.version, "evidence": args.evidence}
    if kind == "requirements":
        value["classification"] = args.classification
    if kind == "knowledge":
        value["scope"] = args.scope
        if status == "verified" and not (args.evidence or refs):
            raise Error("Verified knowledge requires an evidence reference.")
        if args.vector:
            value["embedding"] = index.load_vector(args.vector)
    if kind == "specs":
        if not all((args.goal, args.constraints, args.behavior, args.criterion, args.requirement)):
            raise Error("A spec needs --goal, --constraints, --behavior, --criterion and --requirement.")
        value.update(goal=args.goal, constraints=args.constraints, behavior=args.behavior,
                     criteria=args.criterion, dependencies=args.depends)
    return workflow.add_record(ws, kind, args.id, args.text, **value)


def execute(args):
    action = args.command
    if action == "_hook":
        return adapters.dispatch_hook(args.platform, args.event, plugin=args.plugin)
    if action == "adapter-config":
        return adapters.hook_config(args.platform)
    if action == "profile":
        guide = json.loads(files("ud.data").joinpath("specializations.json").read_text(encoding="utf-8"))
        selected = workflow.mode(args.complexity, args.risk, args.parallel, args.mode)
        return {"mode": selected, "steps": workflow.WORKFLOWS[selected],
                "specialization": guide.get(args.specialization), "roles": workflow.ROLES}
    if action == "doctor":
        with sqlite3.connect(":memory:") as database:
            try:
                database.execute("CREATE VIRTUAL TABLE test USING fts5(text)")
                fts5 = True
            except sqlite3.OperationalError:
                fts5 = False
        return {"python": sys.version.split()[0], "git": bool(shutil.which("git")), "fts5": fts5,
                "platforms_on_path": {name: bool(shutil.which(exe)) for name, exe in {
                    "antigravity": "antigravity", "antigravity-cli": "agy", "claude-code": "claude",
                    "codex": "codex", "gemini-cli": "gemini", "opencode": "opencode", "cursor": "cursor"}.items()}}
    if action in {"install", "uninstall"} and args.user:
        return adapters.install(None, args.platform, selected=args.skill, hooks=args.hooks, user=True,
                                remove=action == "uninstall")
    if action in {"init", "onboard"}:
        ws = Workspace(args.project or Path.cwd())
        if action == "onboard":
            return onboarding.onboard(ws, args.name or ws.root.name)
        return ws.init(args.name or ws.root.name)
    ws = Workspace(args.project) if args.project else Workspace.discover(Path.cwd())
    cfg = ws.config()
    if action == "mcp":
        if not args.project:
            raise Error("MCP requires an explicit --project root.")
        mcp.serve(ws)
        return None
    if action == "status":
        return {"project": cfg, "head": ws.head(), "status": read(ws.path("STATUS.md")),
                "checkpoint": ws.path("checkpoints/latest.json").is_file()}
    if action in {"resume", "context", "handoff"}:
        if action == "handoff" and args.text is not None:
            ws.edit("HANDOFF.md", args.text)
            recovery.checkpoint(ws, "handoff")
        return selection.context(ws, args.task, query=args.query, budget=args.budget, level=args.level)
    if action == "update":
        ws.edit(args.page, read(args.file) if args.file else args.text, args.expect_sha256)
        return {"updated": args.page}
    if action == "snippet":
        return selection.snippet(ws, args.path, args.start, args.end)
    if action == "log":
        return recovery.journal(ws, args.message)
    if action == "checkpoint":
        return recovery.checkpoint(ws, args.reason)
    if action == "compact":
        return recovery.repair_journal_links(ws) if args.repair_links else recovery.compact(ws)
    if action == "recover":
        return recovery.recover(ws, args.id, args.apply, args.materialize)
    if action == "sessions":
        if args.operation == "history":
            return sessions.history(ws, args.limit)
        if args.operation == "context-budget":
            if not 512 <= args.characters <= 12000:
                raise Error("Hook context budget must be 512–12000 Unicode characters.")
            with ws.lock():
                cfg = ws.config()
                cfg["context_budget"] = args.characters
                atomic(ws.path("project.json"), json_text(cfg))
            return {"context_characters": args.characters}
        return sessions.capture_setting(ws, args.format, getattr(args, "directory", None),
                                        disable=args.operation == "capture-disable",
                                        heuristic=getattr(args, "heuristic", False))
    if action == "learn":
        if args.operation == "queue":
            return sessions.pending(ws, args.limit, args.offset, args.include_reviewed)
        if args.operation == "preview":
            task = ws.record("tasks", args.task)["id"] if args.task else None
            return sessions.learn(ws, args.source, args.format, apply=args.apply, task_id=task,
                                  heuristic=args.heuristic)
        return sessions.review(ws, args.id, args.operation == "approve", getattr(args, "text", None))
    if action == "search":
        if args.vector and args.mode != "semantic":
            raise Error("--vector requires semantic mode.")
        try:
            vector = index.load_vector(args.vector) if args.vector else None
        except FileNotFoundError:
            vector = None
        hits, _, fallback = index.lookup(ws, args.query, mode=args.mode, historical=args.history,
                                         limit=args.limit, task=args.task, vector=vector)
        if fallback:
            print(f"Universal Developer: {fallback}", file=sys.stderr)
        bounded, truncated = index.bound_hits(hits, args.result_characters)
        if truncated:
            print("Universal Developer: search result budget reached.", file=sys.stderr)
        return bounded
    if action == "tasks":
        if args.action == "list":
            return workflow.task_queue(ws)
        if args.action == "show":
            identifier = ws.record("tasks", args.id)["id"]
            return next(row for row in workflow.task_queue(ws) if row["id"] == identifier)
        if args.action == "add":
            return workflow.add_task(ws, args)
        links = {}
        for kind in workflow.TASK_LINKS:
            for operation, prefix in (("add", ""), ("remove", "remove_"), ("replace", "replace_")):
                values = getattr(args, prefix + kind[:-1])
                if values:
                    links[kind] = operation, values
        if not args.status and not links:
            raise Error("Specify --status or at least one task link operation.")
        if args.strategy and args.status != "in-progress":
            raise Error("--strategy requires --status in-progress.")
        return workflow.transition(ws, args.id, args.status, args.owner, args.reason, args.strategy, links=links)
    if action in {"requirements", "decisions", "specs", "knowledge"}:
        return structured(ws, args)
    if action == "attempt":
        return workflow.attempt(ws, args.task, args.strategy, args.reason, args.severity)
    if action == "verify":
        return workflow.run_check(ws, args)
    if action == "audit":
        return workflow.audit(ws)
    if action == "migrate":
        return onboarding.migrate(ws, args.source, args.kind, args.apply)
    if action == "migrate-approve":
        return onboarding.approve_modlog(ws, args.id)
    if action == "export":
        return onboarding.export(ws, args.path)
    if action == "import":
        return onboarding.import_bundle(ws, args.path, args.apply)
    if action in {"install", "uninstall"}:
        return adapters.install(ws, args.platform, selected=args.skill, hooks=args.hooks, user=False,
                                remove=action == "uninstall")
    if action == "worktree":
        return workflow.worktree(ws, args.task, args.path)
    if action == "activation":
        with ws.lock():
            cfg = ws.config()
            cfg["active"] = args.state == "enable"
            atomic(ws.path("project.json"), json_text(cfg))
        return cfg
    raise Error("Unknown command.")


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    argv = list(sys.argv[1:] if argv is None else argv)
    check = []
    if "--" in argv:
        separator = argv.index("--")
        check = argv[separator + 1:]
        argv = argv[:separator]
    cli = parser()
    args = cli.parse_args(argv)
    if check and args.command != "verify":
        cli.error("Executable arguments after -- are supported only by verify.")
    args.check = check
    try:
        result = execute(args)
        if result is not None:
            indent = None if args.command == "search" else 2
            print(result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, indent=indent))
        if args.command == "verify" and result["outcome"] != "verified":
            return 1
        return 0
    except (Error, ValueError, OSError, KeyError, TypeError) as exc:
        print(f"ud: {exc}", file=sys.stderr)
        return 2
