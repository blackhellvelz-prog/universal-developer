"""Journal rotation, durable checkpoints and selective recovery."""

from contextlib import nullcontext
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import tempfile
from urllib.parse import unquote

from .storage import (EDITABLE, MEMORY, RECORDS, SAFE_DOCS, Error, MAX_FILE, Workspace,
                      atomic, checked_text, digest, json_text, key, now, read, read_bytes, unique)

SNAPSHOT_LIMIT = MAX_FILE * 8
TOTAL_LIMIT = MAX_FILE * 64
HEX = re.compile(r"[a-f0-9]{64}\Z")
JOURNAL_ARCHIVE = "archive/devlog/"
PREVIOUS_SEGMENT = re.compile(
    r"\A(?P<opening># Development journal\r?\n\r?\nPrevious segment: \[archive\]\()"
    r"(?:archive/devlog/)?(?P<id>[a-f0-9]{64})\.md\)"
)
LEGACY_IMPORT = re.compile(
    r"(?m)^(Approved MODLOG history: \[([a-f0-9]{27})\]\()archive/devlog/(imports/\2\.txt\))"
)
LINK_START = re.compile(r"(?<!\\)\[(?:\\.|[^\[\]\\\r\n])+\]\(")
REFERENCE_START = re.compile(r"^ {0,3}\[(?:\\.|[^\[\]\\\r\n])+\]:[ \t]+")
TITLE = r"(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|\((?:\\.|[^()\\])*\))"
REFERENCE_TAIL = re.compile(r"(?:[ \t]+" + TITLE + r")?[ \t]*")
INLINE_TAIL = re.compile(r"(?:[ \t]+" + TITLE + r")?[ \t]*\)")
BLOCKQUOTE = re.compile(r"^ {0,3}>[ \t]?")
TICKS = re.compile(r"`+")
IMPORT_MARKER = re.compile(r"<!-- ud-modlog:([a-f0-9]{27}) -->")
APPROVAL = re.compile(r"Approved MODLOG history: \[([a-f0-9]{27})\]"
                      r"\((?:archive/devlog/)?imports/\1\.txt\)[ \t]*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)")
SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.I)


def journal(ws, message):
    checked_text(message, 4000)
    with ws.lock():
        return append_journal(ws, message)


def append_journal(ws, message):
    """Append a journal entry while the caller holds the workspace lock."""
    path = ws.path("DEVLOG.md")
    original = read(path, SNAPSHOT_LIMIT)
    head = ws.head()
    commit = f"\n\nGit: {head}" if head else ""
    entry = f"\n\n## {now()}\n\n{message.strip()}{commit}\n"
    updated = original.rstrip() + entry
    if len(updated.encode("utf-8")) > 32768:
        rotate(ws, original)
        updated = read(path).rstrip() + entry
    atomic(path, updated)
    return {"journal": "DEVLOG.md", "head": head}


def destination_end(line, start):
    """Return the end of a same-line Markdown destination."""
    if start >= len(line):
        return None
    if line[start] == "<":
        match = re.match(r"<(?:\\[<>]|[^<>\r\n])*>", line[start:])
        return start + match.end() if match else None
    depth = 0
    cursor = start
    while cursor < len(line):
        character = line[cursor]
        if character in "<>" or character.isspace():
            break
        if character == "\\" and cursor + 1 < len(line) and line[cursor + 1] in r"\()<>":
            cursor += 2
            continue
        if character == "(":
            depth += 1
        elif character == ")":
            if depth == 0:
                break
            depth -= 1
        cursor += 1
    return cursor if cursor > start and depth == 0 else None


def inline_mask(line):
    """Protect literal backtick spans while retaining original string offsets."""
    ticks = list(TICKS.finditer(line))
    next_equal = {}
    following = {}
    for index in range(len(ticks) - 1, -1, -1):
        width = len(ticks[index][0])
        if width in following:
            next_equal[index] = following[width]
        following[width] = index
    fragments = []
    offset = 0
    index = 0
    while index < len(ticks):
        closing = next_equal.get(index)
        if closing is None:
            index += 1
            continue
        start, end = ticks[index].start(), ticks[closing].end()
        fragments.extend((line[offset:start], " " * (end - start)))
        offset = end
        index = closing + 1
    return "".join([*fragments, line[offset:]])


def move_line_links(line, should_move):
    # A reference definition has one destination; its optional title is literal text.
    reference = REFERENCE_START.match(line)
    links = (reference,) if reference else LINK_START.finditer(inline_mask(line))
    fragments = []
    offset = 0
    for link in links:
        start = link.end()
        if start < offset:
            continue
        end = destination_end(line, start)
        if end is None:
            continue
        tail = line[end:].rstrip("\r\n")
        if (reference and not REFERENCE_TAIL.fullmatch(tail)) or (not reference and not INLINE_TAIL.match(tail)):
            continue
        target = line[start:end]
        angled = target.startswith("<")
        target = target[1:-1] if angled else target
        if not target or target.startswith(("#", "?", "/", "\\")) or SCHEME.match(target):
            continue
        path, suffix = re.match(r"^([^?#]*)(.*)$", target).groups()
        if not should_move(path):
            continue
        trailing_slash = "/" if path.endswith("/") else ""
        path = posixpath.normpath(path)
        relocated = (path[len(JOURNAL_ARCHIVE):] if path.startswith(JOURNAL_ARCHIVE)
                     else posixpath.join("../..", path)) + trailing_slash + suffix
        fragments.extend((line[offset:start], f"<{relocated}>" if angled else relocated))
        offset = end
    return "".join([*fragments, line[offset:]])


def rebase_journal_links(text, should_move=lambda path: True):
    """Rebase supported local links while keeping code and source quotations literal."""
    output = []
    fence = None
    imported = False
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        content = line
        depth = 0
        while quote := BLOCKQUOTE.match(content):
            depth += 1
            content = content[quote.end():]
        prefix_length = len(line) - len(content)
        if fence and depth < fence[0]:
            fence = None
        boundary = FENCE.match(content)
        if fence:
            if (boundary and depth == fence[0] and boundary[1][0] == fence[1][0] and
                    len(boundary[1]) >= len(fence[1]) and not boundary[2].strip()):
                fence = None
        elif not (imported and depth):
            if boundary:
                fence = (depth, boundary[1])
            elif not content.startswith(("    ", "\t")):
                if not depth and line.startswith("## "):
                    imported = False
                if not depth and (marker := IMPORT_MARKER.fullmatch(line.rstrip("\r\n"))):
                    approval = (APPROVAL.match(lines[index + 2].rstrip("\r\n"))
                                if index + 2 < len(lines) else None)
                    imported = approval is not None and approval[1] == marker[1]
                line = line[:prefix_length] + move_line_links(content, should_move)
        output.append(line)
    return "".join(output)


def read_journal_archive(path, identifier):
    raw = read_bytes(path, SNAPSHOT_LIMIT)
    if digest(raw) != identifier:
        raise Error("Journal archive checksum mismatch.")
    return raw.decode("utf-8")


def journal_archive_target(ws, value):
    identifier = digest(value.encode("utf-8"))
    path = ws.path(f"{JOURNAL_ARCHIVE}{identifier}.md")
    if path.exists():
        read_journal_archive(path, identifier)
    return identifier, path


def write_journal_archive(ws, value):
    identifier, archive = journal_archive_target(ws, value)
    if not archive.exists():
        atomic(archive, value, exclusive=True)
    return identifier


def rotate(ws, original):
    identifier = write_journal_archive(ws, rebase_journal_links(original))
    relative = f"{JOURNAL_ARCHIVE}{identifier}.md"
    # Publish the pointer only after the relocated segment is available.
    atomic(ws.path("DEVLOG.md"), f"# Development journal\n\nPrevious segment: [archive]({relative})\n")
    return relative


def repoint_segment(text, identifier, *, archived):
    prefix = "" if archived else JOURNAL_ARCHIVE
    return PREVIOUS_SEGMENT.sub(lambda link: f"{link['opening']}{prefix}{identifier}.md)", text, count=1)


def orphaned_legacy_link(ws, path):
    """Repair only the old active-relative interpretation proved by a local target."""
    target = unquote(re.sub(r"\\([()<>\\])", r"\1", path))
    try:
        current = (ws.home / JOURNAL_ARCHIVE / target).resolve()
        original = (ws.home / target).resolve()
        return (current.is_relative_to(ws.root) and original.is_relative_to(ws.root)
                and not current.exists() and original.exists())
    except (OSError, ValueError):
        return False


def repair_journal_links(ws):
    """Repair links by publishing a replacement chain and retaining the original segments."""
    with ws.lock():
        active = ws.path("DEVLOG.md")
        original = read(active, SNAPSHOT_LIMIT)
        link = PREVIOUS_SEGMENT.match(original)
        chain = {}
        while link:
            identifier = link["id"]
            if identifier in chain:
                raise Error("Journal archive chain has a cycle.")
            value = read_journal_archive(ws.path(f"{JOURNAL_ARCHIVE}{identifier}.md"), identifier)
            chain[identifier] = value
            link = PREVIOUS_SEGMENT.match(value)
        repaired = {}
        pending = {}
        previous = None
        for identifier, value in reversed(chain.items()):
            updated = LEGACY_IMPORT.sub(r"\1\3", value)
            updated = rebase_journal_links(updated, lambda path: orphaned_legacy_link(ws, path))
            if previous is not None:
                updated = repoint_segment(updated, previous, archived=True)
            if updated != value:
                updated += f"\n<!-- ud-derived-from:{identifier} -->\n"
                previous, archive = journal_archive_target(ws, updated)
                pending[archive] = updated
                repaired[identifier] = previous
            else:
                previous = identifier
        if repaired:
            for archive, value in pending.items():
                if not archive.exists():
                    atomic(archive, value, exclusive=True)
            atomic(active, repoint_segment(original, previous, archived=False))
        return {"repaired": repaired, "archive": f"{JOURNAL_ARCHIVE}{previous}.md" if previous else None}


def compact(ws):
    with ws.lock():
        original = read(ws.path("DEVLOG.md"), SNAPSHOT_LIMIT)
        if "\n## " not in original:
            return {"archive": None}
        return {"archive": rotate(ws, original)}


def active_members(ws):
    return {name for name in SAFE_DOCS if ws.path(name).is_file()} | {
        f"records/{kind}/{path.name}" for kind in RECORDS if kind != "imports"
        for path in ws.path(f"records/{kind}").glob("*.json") if path.is_file()
    } | {
        f"runtime/candidates/{path.name}" for path in ws.path("runtime/candidates").glob("*.json")
        if path.is_file()
    }


def checkpoint(ws, reason, *, deduplicate=False):
    checked_text(reason, 300)
    with ws.lock():
        config = ws.config()
        files = {}
        size = 0
        names = sorted(active_members(ws))
        schema = 3 if any(name.startswith("runtime/candidates/") for name in names) else 2
        for rel in names:
            validate_member(rel, schema)
            value = checked_text(read(ws.path(rel)))
            data = value.encode("utf-8")
            size += len(data)
            if size > TOTAL_LIMIT:
                raise Error("Active memory exceeds the 64 MiB checkpoint limit.")
            checksum = digest(data)
            blob = ws.path(f"checkpoints/blobs/{checksum}.txt")
            if not blob.is_file():
                atomic(blob, value, exclusive=True)
            elif digest(read_bytes(blob)) != checksum:
                raise Error("Checkpoint blob integrity check failed.")
            files[rel] = checksum
        latest = ws.path("checkpoints/latest.json")
        head = ws.head()
        if deduplicate and latest.is_file():
            marker = json.loads(read(latest))
            previous = read_snapshot(ws, marker["id"], marker["sha256"])
            if previous["head"] == head and previous["schema"] == schema and previous["files"] == files:
                return {"id": previous["id"], "file_count": len(files), "head": head}
        identifier = unique()
        snapshot = {"id": identifier, "schema": schema, "project": config["id"], "reason": reason,
                    "created": now(), "head": head, "files": files, "name": config["name"]}
        path = ws.path(f"checkpoints/{identifier}.json")
        serialized = json_text(snapshot)
        atomic(path, serialized, exclusive=True)
        atomic(ws.path("checkpoints/latest.json"), json_text({"id": identifier, "sha256": digest(serialized.encode())}))
        return {"id": identifier, "file_count": len(files), "head": snapshot["head"], "bytes": size}


def validate_member(rel, schema):
    if rel in SAFE_DOCS:
        return
    parts = PurePosixPath(rel).parts
    if len(parts) != 3 or not parts[2].endswith(".json") or rel != "/".join(parts):
        raise Error("Unexpected checkpoint member.")
    if not (parts[0] == "records" and parts[1] in RECORDS or
            schema == 3 and parts[:2] == ("runtime", "candidates")):
        raise Error("Unexpected checkpoint member.")
    key(parts[2][:-5])


def read_snapshot(ws, identifier, checksum=None):
    identifier = key(identifier)
    payload = read_bytes(ws.path(f"checkpoints/{identifier}.json"), SNAPSHOT_LIMIT)
    if checksum and checksum != digest(payload):
        raise Error("Latest checkpoint checksum mismatch.")
    snapshot = json.loads(payload)
    if (not isinstance(snapshot, dict) or snapshot.get("schema") not in {1, 2, 3} or
            not isinstance(snapshot.get("files"), dict) or snapshot.get("project") != ws.config()["id"] or
            snapshot.get("id") != identifier or "head" not in snapshot):
        raise Error("Checkpoint belongs to another project, identifier or schema.")
    return snapshot


def members(ws, snapshot):
    for rel, entry in snapshot["files"].items():
        validate_member(rel, snapshot["schema"])
        if snapshot["schema"] in {2, 3}:
            if not isinstance(entry, str) or not HEX.fullmatch(entry):
                raise Error("Invalid checkpoint blob hash.")
            entry_path = ws.path(f"checkpoints/blobs/{entry}.txt")
            if not entry_path.is_file():
                raise Error(f"Checkpoint blob is missing for {rel}.")
            raw = read_bytes(entry_path)
            if digest(raw) != entry:
                raise Error(f"Checkpoint blob checksum mismatch for {rel}.")
            value = raw.decode("utf-8")
        else:
            value = entry
        yield rel, checked_text(value)


def materialize(ws, destination, snapshot, data):
    target = Path(destination).resolve()
    if target == ws.root or target.is_relative_to(ws.root):
        raise Error("Restore into a separate project directory.")
    if any(path.name.casefold() in {"universal-modder", "universal-modder-main"}
           for path in (target, *target.parents)):
        raise Error("Universal Modder directories are protected.")
    ancestor = next(path for path in (target, *target.parents) if path.is_dir())
    Workspace(ancestor).protect()
    target.mkdir(parents=True, exist_ok=True)
    output = Workspace(target)
    output.protect()
    if output.home.exists():
        raise Error("Destination already contains project memory.")
    with tempfile.TemporaryDirectory(dir=target, prefix=".ud-restore-") as stage:
        staged = Workspace(stage)
        staged.init(snapshot.get("name") or ws.config()["name"])
        if snapshot["schema"] == 3:
            atomic(staged.path("runtime/.gitignore"), "*\n", exclusive=True)
        for rel, value in data:
            atomic(staged.path(rel), value)
        config = staged.config()
        config.update(id=snapshot["project"], restored_checkpoint=snapshot["id"])
        atomic(staged.path("project.json"), json_text(config))
        checkpoint(staged, "restored project memory")
        os.rename(staged.home, output.home)
    return str(output.root)


def recovery_snapshot(ws, identifier):
    if identifier is not None:
        snapshot = read_snapshot(ws, identifier)
        return snapshot, dict(members(ws, snapshot)), None
    try:
        marker = json.loads(read(ws.path("checkpoints/latest.json")))
        checksum = marker["sha256"]
        if not isinstance(checksum, str) or not HEX.fullmatch(checksum):
            raise Error("Latest checkpoint marker has an invalid hash.")
        snapshot = read_snapshot(ws, marker["id"], checksum)
        return snapshot, dict(members(ws, snapshot)), None
    except (Error, OSError, ValueError, KeyError, TypeError) as failure:
        newest = None
        for path in ws.path("checkpoints").glob("*.json"):
            if path.name == "latest.json":
                continue
            try:
                snapshot = read_snapshot(ws, path.stem)
                rank = (snapshot["created"], snapshot["id"])
                if not isinstance(rank[0], str) or (newest and rank <= newest[0]):
                    continue
                data = dict(members(ws, snapshot))
            except (Error, OSError, ValueError, KeyError, TypeError):
                continue
            newest = rank, snapshot, data
        if newest:
            warning = "Latest checkpoint unavailable. Selected the newest intact local snapshot."
            return newest[1], newest[2], warning
        raise Error("Latest checkpoint unavailable and no intact local snapshot was found.") from failure


def recover(ws, identifier=None, apply=None, destination=None):
    with (ws.lock() if apply else nullcontext()):
        snapshot, data, warning = recovery_snapshot(ws, identifier)
        added = sorted(active_members(ws) - data.keys())
        removed = []
        modified = []
        for rel, previous in sorted(data.items()):
            path = ws.path(rel)
            if not path.is_file():
                removed.append(rel)
            elif read(path) != previous:
                modified.append(rel)
        if apply is not None:
            if apply not in EDITABLE or apply not in data:
                raise Error("Recovery can restore one editable memory page at a time.")
            target = ws.path(apply)
            if apply in modified:
                atomic(ws.path(f"archive/recovery/{unique()}-{apply}"), read(target), exclusive=True)
            if apply in removed or apply in modified:
                atomic(target, data[apply])
        restored = materialize(ws, destination, snapshot, data.items()) if destination else None
        return {"checkpoint": snapshot["id"], "head": snapshot["head"], "added": added, "removed": removed,
                "modified": modified, "changed": sorted(added + removed + modified),
                "fallback": warning, "restored": apply, "destination": restored}
