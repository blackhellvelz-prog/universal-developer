"""Lifecycle metadata and opt-in extraction of reviewable knowledge."""

import json
from pathlib import Path
import re

from .storage import Error, Workspace, atomic, checked_text, digest, json_text, key, now, read, safe_under

CAPTURE_FORMATS = ("notes", "structured", "codex", "claude-code")
HOOK_CAPTURE_FORMATS = ("codex", "claude-code")
NOTE_TAG = re.compile(
    r"^\s*(?:(?:[-*]|\d+\.)\s+)?(?:#{1,4}\s+)?(?:UD[ -])?"
    r"(decision|lesson|failure|requirement|решение|урок|ошибка|требование)\s*:\s*(.+)$",
    re.IGNORECASE,
)
PROSE = (
    ("decision", re.compile(r"^\s*(?:we decided to|I decided to|we agreed to)\s+(.+)$", re.I)),
    ("failure", re.compile(r"^\s*(?:this failed because|the attempt failed because)\s+(.+)$", re.I)),
    ("lesson", re.compile(r"^\s*(?:we learned that|I learned that)\s+(.+)$", re.I)),
)
KINDS = {"решение": "decision", "урок": "lesson", "ошибка": "failure", "требование": "requirement"}
MAX_TAIL = 512 * 1024
MAX_HEADER = 128 * 1024
MAX_CANDIDATES = 40
STOP_EVENTS = {"Stop", "PreCompact", "SessionEnd", "Interrupt"}
ROLES = {"user", "assistant"}


def runtime(ws):
    """Local runtime state stays outside Git, exports and checkpoint memory."""
    root = ws.path("runtime")
    ignore = ws.path("runtime/.gitignore")
    if not ignore.exists():
        atomic(ignore, "*\n", exclusive=True)
    return root


def record_event(ws, platform, session, event, checkpoint_id=None, *, checkpoint_error=None,
                 packet=None, boundary=None, capture=None):
    if not isinstance(session, str) or not session or len(session) > 512:
        return packet is not None and event == "SessionStart"
    identity = digest((platform + "\0" + session).encode())[:24]
    with ws.lock():
        runtime(ws)
        path = ws.path(f"runtime/sessions/{identity}.json")
        previous = json.loads(read(path)) if path.exists() else {
            "id": identity, "platform": platform, "started": now(), "events": {},
        }
        if packet is not None:
            content = packet.encode("utf-8")
            fingerprint = digest(content)
            offered = previous.get("context_offer", {})
            if event != "SessionStart" and offered.get("sha256") == fingerprint:
                return False
            previous["context_offer"] = {"sha256": fingerprint, "event": event, "boundary": boundary,
                                         "characters": len(packet), "bytes": len(content),
                                         "count": offered.get("count", 0) + 1}
        if capture is not None:
            previous["capture"] = capture
        previous["last_event"] = event
        previous["updated"] = now()
        previous["events"][event] = previous["events"].get(event, 0) + 1
        if checkpoint_id:
            previous["checkpoint"] = checkpoint_id
            previous.pop("last_checkpoint_error", None)
        elif checkpoint_error:
            previous["last_checkpoint_error"] = {"event": event, "at": previous["updated"],
                                                 "type": checkpoint_error}
        atomic(path, json_text(previous))
    return packet is not None


def history(ws, limit):
    if not 1 <= limit <= 100:
        raise Error("Session limit must be 1–100.")
    directory = ws.path("runtime/sessions")
    rows = [json.loads(read(ws.path(f"runtime/sessions/{path.name}"), 8192))
            for path in directory.glob("*.json")]
    return sorted(rows, key=lambda row: (row["updated"], row["id"]), reverse=True)[:limit]


def capture_setting(ws, platform, directory=None, disable=False, *, heuristic=False):
    if platform not in HOOK_CAPTURE_FORMATS:
        raise Error("Select a transcript format for automatic capture.")
    with ws.lock():
        runtime(ws)
        path = ws.path("runtime/capture.json")
        config = json.loads(read(path)) if path.is_file() else {}
        if disable:
            config.pop(platform, None)
        else:
            target = Path(directory).resolve(strict=True)
            if not target.is_dir():
                raise Error("Capture source must be an explicitly selected directory.")
            # Validate the canonical directory before saving, including its path syntax.
            checked_text(str(target), 4096)
            if target == Path(target.anchor):
                raise Error("Select the transcript folder rather than a whole volume.")
            config[platform] = {"directory": str(target), "heuristic": True} if heuristic else str(target)
        atomic(path, json_text(config))
    return {"format": platform, "enabled": not disable}


def authorized_source(ws, platform, filename):
    cfg_path = ws.path("runtime/capture.json")
    approved = json.loads(read(cfg_path)).get(platform) if cfg_path.is_file() else None
    if not approved:
        return None, False, "disabled"
    heuristic = isinstance(approved, dict) and approved.get("heuristic") is True
    if isinstance(approved, dict):
        approved = approved["directory"]
    if not filename or not isinstance(filename, str):
        return None, heuristic, "source-unavailable"
    root = Path(approved).resolve(strict=True)
    path = Path(filename)
    if not path.is_absolute():
        return None, heuristic, "source-unavailable"
    try:
        rel = path.relative_to(root)
    except ValueError:
        return None, heuristic, "source-not-authorized"
    current = safe_under(root, rel)
    if current.suffix.casefold() != ".jsonl" or not current.is_file():
        return None, heuristic, "source-unavailable"
    return current, heuristic, None


def rows(raw):
    for line in raw.splitlines():
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if isinstance(row, dict):
            yield row


def same_project(header, ws, format, session_id):
    if not isinstance(session_id, str) or not session_id:
        return False
    for row in rows(header):
        if format == "codex" and row.get("type") == "session_meta":
            meta = row.get("payload")
            if isinstance(meta, dict) and meta.get("id") == session_id and matches_root(ws, meta.get("cwd")):
                return True
        elif format == "claude-code":
            if row.get("sessionId") == session_id and matches_root(ws, row.get("cwd")):
                return True
    return False


def matches_root(ws, value):
    if not isinstance(value, str) or not Path(value).is_absolute():
        return False
    try:
        return Workspace.discover(value).root == ws.root
    except (Error, OSError):
        return False


def message_text(record, format):
    if format == "codex":
        message = record.get("payload")
        if record.get("type") != "response_item" or not isinstance(message, dict) or message.get("type") != "message":
            return
        role = message.get("role")
        part_types = {"input_text"} if role == "user" else {"output_text"}
    elif format == "claude-code":
        if record.get("type") not in ROLES or record.get("isMeta"):
            return
        message = record.get("message")
        if not isinstance(message, dict):
            return
        role = message.get("role")
        part_types = {"text"}
    else:
        message = record
        role = message.get("role")
        part_types = {"text", "input_text", "output_text"}
    if role not in ROLES:
        return
    content = message.get("content")
    if isinstance(content, str):
        yield role, content
    elif isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") in part_types and isinstance(part.get("text"), str):
                yield role, part["text"]


class CaptureProvenanceError(Error):
    """The transcript does not belong to the selected project and session."""


def transcript_messages(tail, format, start):
    for line in tail.splitlines(keepends=True):
        for row in rows(line):
            for role, text in message_text(row, format):
                yield role, text, start, digest(line.rstrip(b"\r\n")), row.get("timestamp")
        start += len(line)


def candidates(ws, path, format, session_id=None, *, task_id=None, heuristic=False):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise Error("Select a regular session export.")
    with path.open("rb") as stream:
        total = stream.seek(0, 2)
        if session_id is not None:
            stream.seek(0)
            header = stream.read(MAX_HEADER)
            if not same_project(header, ws, format, session_id):
                raise CaptureProvenanceError("Transcript provenance does not match this project and session.")
        stream.seek(max(0, total - MAX_TAIL))
        if total > MAX_TAIL:
            stream.readline()
        start = stream.tell()
        tail = stream.read(MAX_TAIL)
    partial = bool(session_id and tail and not tail.endswith(b"\n"))
    if partial:
        tail = tail[:tail.rfind(b"\n") + 1]
    messages = (("user", tail.decode("utf-8", "replace"), start, digest(tail), None),) if format == "notes" else (
        transcript_messages(tail, format, start))
    found = {}
    skipped = 0
    project = ws.config()["id"]
    origin = digest((session_id or path.name).encode())[:24]
    for role, message, offset, fragment, timestamp in messages:
        fenced = False
        for line_number, line in enumerate(message.splitlines(), 1):
            if re.match(r"^\s*(?:\x60{3,}|~{3,})", line):
                fenced = not fenced
                continue
            tag = None if fenced else NOTE_TAG.fullmatch(line)
            if tag:
                raw_kind = tag[1].casefold()
                kind, text = KINDS.get(raw_kind, raw_kind), tag[2]
                extraction = "tag"
            elif not fenced and heuristic:
                extracted = next(((kind, match[1]) for kind, pattern in PROSE
                                  if (match := pattern.fullmatch(line))), None)
                if not extracted:
                    continue
                kind, text = extracted
                extraction = "local-prose"
            else:
                continue
            note = " ".join(text.split())
            try:
                if len(note) < 16 or len(note) > 500 or "\ufffd" in note:
                    raise Error("Candidate requires a short self-contained statement.")
                checked_text(note, 2048)
            except Error:
                skipped += 1
                continue
            identity = kind + "\0" + note.casefold()
            if task_id:
                identity += "\0task:" + task_id
            identifier = "learn-" + digest(identity.encode())[:24]
            stamp = timestamp if isinstance(timestamp, str) and re.fullmatch(r"[0-9T:Z.+-]{8,40}", timestamp) else None
            found.pop(identifier, None)
            found[identifier] = {"id": identifier, "kind": kind, "text": note, "speaker": role,
                                 "format": format, "origin": origin, "status": "pending",
                                 "provenance": {"project": project, "session": origin, "task": task_id,
                                                "byte_offset": offset, "record_sha256": fragment,
                                                "message_line": line_number, "message_time": stamp,
                                                "method": extraction,
                                                "binding": "host-session" if session_id else "selected-export"}}
            if len(found) > MAX_CANDIDATES:
                found.pop(next(iter(found)))
    return {"candidates": list(found.values()), "skipped": skipped, "tail_only": total > MAX_TAIL,
            "partial": partial, "complete_offset": start + len(tail), "tail_sha256": digest(tail)}


def learn(ws, source, format, apply=False, session_id=None, *, task_id=None, heuristic=False):
    extracted = candidates(ws, source, format, session_id, task_id=task_id, heuristic=heuristic)
    written = 0
    if apply:
        with ws.lock():
            runtime(ws)
            cursor = None
            state = {"offset": extracted["complete_offset"], "sha256": extracted["tail_sha256"],
                     "task": task_id, "heuristic": heuristic}
            if session_id:
                identity = digest((format + "\0" + session_id + "\0" + str(Path(source))).encode())[:24]
                cursor = ws.path(f"runtime/capture-cursors/{identity}.json")
                if cursor.is_file() and json.loads(read(cursor, 8192)) == state:
                    return {**extracted, "written": 0, "state": "replayed"}
            for candidate in extracted["candidates"]:
                path = ws.path(f"runtime/candidates/{candidate['id']}.json")
                if not path.exists():
                    atomic(path, json_text({**candidate, "created": now()}), exclusive=True)
                    written += 1
            if cursor:
                atomic(cursor, json_text(state))
    outcome = "candidates-written" if written else "no-new-candidates"
    return {**extracted, "written": written, "state": outcome}


def pending(ws, limit=40, offset=0, include_reviewed=False):
    if not 1 <= limit <= 100 or offset < 0:
        raise Error("Candidate limit must be 1–100 and offset must be nonnegative.")
    paths = sorted(ws.path("runtime/candidates").glob("*.json"))
    items = []
    skipped = 0
    for path in paths:
        candidate = json.loads(read(ws.path(f"runtime/candidates/{path.name}"), 8192))
        if not include_reviewed and candidate["status"] != "pending":
            continue
        if skipped < offset:
            skipped += 1
            continue
        items.append(candidate)
        if len(items) == limit:
            break
    return items


def review(ws, identifier, approve, text=None):
    key(identifier)
    with ws.lock():
        path = ws.path(f"runtime/candidates/{identifier}.json")
        if not path.is_file():
            raise Error("Candidate was not found.")
        candidate = json.loads(read(path, 8192))
        if candidate["status"] != "pending":
            return candidate
        if approve:
            if candidate["kind"] == "requirement":
                raise Error("Use requirements add with the confirmed wording and user source.")
            note = checked_text(text if text is not None else candidate["text"], 2048).strip()
            if not note:
                raise Error("Reviewed text is empty.")
            row = {"id": identifier, "text": note, "source": {
                "format": candidate["format"], "origin": candidate["origin"], "kind": candidate["kind"],
            }, "status": "active", "scope": "failure" if candidate["kind"] == "failure" else "project",
                   "created": now(), "reviewed": True, "refs": []}
            provenance = candidate.get("provenance")
            if provenance is not None:
                row["source"]["provenance"] = provenance
                if provenance.get("task"):
                    row["tasks"] = [provenance["task"]]
            existing = ws.path(f"records/knowledge/{identifier}.json")
            if existing.exists():
                previous = ws.record("knowledge", identifier)
                if previous.get("source") != row["source"] or previous.get("text") != note:
                    raise Error("Knowledge identifier belongs to a different record.")
            else:
                ws.put("knowledge", row)
        candidate["status"] = "approved" if approve else "rejected"
        candidate["reviewed_at"] = now()
        atomic(path, json_text(candidate))
        return candidate


def capture_event(ws, platform, event, payload):
    if event not in STOP_EVENTS or platform not in HOOK_CAPTURE_FORMATS:
        return {"state": "unsupported"}
    session = payload.get("session_id")
    path, heuristic, unavailable = authorized_source(ws, platform, payload.get("transcript_path"))
    if unavailable:
        return {"state": unavailable}
    if not isinstance(session, str) or not session or len(session) > 512:
        return {"state": "provenance-mismatch"}
    tasks = [task["id"] for task in ws.records("tasks") if task["status"] == "in-progress"]
    try:
        result = learn(ws, path, platform, apply=True, session_id=session,
                       task_id=tasks[0] if len(tasks) == 1 else None, heuristic=heuristic)
    except CaptureProvenanceError:
        return {"state": "provenance-mismatch"}
    return {"state": result["state"], "written": result["written"], "skipped": result["skipped"],
            "tail_only": result["tail_only"], "partial": result["partial"]}
