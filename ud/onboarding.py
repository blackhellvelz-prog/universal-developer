"""Read-only reconnaissance and provenance-preserving, explicit imports."""

from pathlib import Path
import json
import re

from .recovery import HEX, JOURNAL_ARCHIVE, append_journal, read_journal_archive
from .storage import Error, MAX_FILE, atomic, checked_text, digest, json_text, key, now, read, read_bytes, safe_under

SOURCES = {
    "modder": ("MODLOG.md", "MODDING_PLAN.md"),
    "gsd": (".planning/PROJECT.md", ".planning/REQUIREMENTS.md", ".planning/STATE.md", ".planning/ROADMAP.md"),
    "openspec": ("openspec/project.md", "openspec/config.yaml"),
    "cross-agent": ("docs/agent-memory/MEMORY.md", "docs/agent-memory/incidents.md"),
}
MANIFESTS = ("pyproject.toml", "package.json", "Cargo.toml", "go.mod", "Gemfile", "pom.xml",
             "build.gradle", "CMakeLists.txt", "project.godot", "pubspec.yaml", "composer.json", "Makefile")
RULES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md", "README.md", "CONTRIBUTING.md")
PORTABLE = {"archive", "records"}
PORTABLE_PAGES = {"PROJECT.md", "STATUS.md", "DEVLOG.md", "HANDOFF.md", "ROADMAP.md",
                  "ARCHITECTURE.md", "CONTEXT_INDEX.md", "KNOWN_ISSUES.md"}


def onboard(ws, name):
    ws.protect()
    status = ws.git("status", "--porcelain=v1", "-uno")
    manifests = [name for name in MANIFESTS if safe_under(ws.root, name).is_file()]
    rules = [name for name in RULES if safe_under(ws.root, name).is_file()]
    components = []
    for item in sorted(ws.root.iterdir()):
        if item.name.startswith(".") or item.name.casefold() in {"node_modules", "venv", "dist", "build"}:
            continue
        try:
            path = safe_under(ws.root, item.name)
        except Error:
            continue
        if path.is_dir():
            components.append(path.name)
    references = [ws.ref(path) for path in [*manifests, *rules]]
    config = ws.init(name)
    inventory = {"project": config["name"], "head": ws.head(), "manifest_files": manifests,
                 "instruction_files": rules, "modified_tracked_entries": (
                     len(status.stdout.splitlines()) if status and status.returncode == 0 else None),
                 "component_directories": components[:30], "references": references,
                 "migration_sources": {kind: [name for name in paths if safe_under(ws.root, name).is_file()]
                                       for kind, paths in SOURCES.items()}}
    with ws.lock():
        path = ws.path("sessions/onboarding.json")
        atomic(path, json_text(inventory))
    return inventory


def import_identity(kind, relative, checksum, *, byte_verified):
    fields = (kind, relative, "raw", checksum) if byte_verified else (kind, relative, checksum)
    return digest("\0".join(fields).encode("utf-8"))[:27]


def import_original_path(checksum):
    if not isinstance(checksum, str) or not HEX.fullmatch(checksum):
        raise Error("Invalid imported original checksum.")
    return f"archive/imports/{checksum}.txt"


def imported_contents(ws, requested, record):
    text = checked_text(record["text"], MAX_FILE // 2)
    checksum = digest(text.encode("utf-8"))
    schema = record.get("schema", 1)
    if schema == 1:
        raw = None
        identifier = import_identity(record["source_type"], record["source_path"], checksum, byte_verified=False)
    elif schema == 2:
        raw_checksum = record["raw_sha256"]
        relative = import_original_path(raw_checksum)
        if record.get("text_sha256") != checksum or record.get("raw_path") != relative:
            raise Error("Quarantined text checksum or original reference mismatch.")
        raw = read_bytes(ws.path(relative), MAX_FILE // 2)
        if digest(raw) != raw_checksum or raw.decode("utf-8-sig") != text:
            raise Error("Quarantined original checksum mismatch.")
        identifier = import_identity(record["source_type"], record["source_path"], raw_checksum, byte_verified=True)
    else:
        raise Error("Unsupported import record schema.")
    if identifier != requested or identifier != record["id"] or checksum != record["sha256"]:
        raise Error("Quarantined import checksum or identity does not match its provenance.")
    return text, raw


def migrate(ws, source, kind, apply):
    root = Path(source).resolve(strict=True)
    source_paths = list(SOURCES[kind])
    patterns = {"openspec": ("openspec/specs/*/spec.md",), "gsd": (".planning/phases/*/*-CONTEXT.md",),
                "cross-agent": ("docs/agent-memory/topics/*.md",)}
    for pattern in patterns.get(kind, ()):
        source_paths.extend(path.relative_to(root).as_posix() for path in sorted(root.glob(pattern)))
    if len(source_paths) > 500:
        raise Error("Import discovery found over 500 documents. Import smaller selections.")
    content = []
    skipped = []
    for rel in dict.fromkeys(source_paths):
        try:
            path = safe_under(root, rel)
            if not path.is_file():
                continue
            raw = read_bytes(path, MAX_FILE // 2)
            checked_text(raw.decode("utf-8-sig"))
        except (Error, UnicodeError, OSError):
            skipped.append(rel)
            continue
        checksum = digest(raw)
        identifier = import_identity(kind, rel, checksum, byte_verified=True)
        content.append((rel, raw, checksum, identifier))
    written = []
    if apply and content:
        with ws.lock():
            for rel, raw, checksum, identifier in content:
                if ws.path(f"records/imports/{identifier}.json").exists():
                    record = ws.record("imports", identifier)
                    _, retained = imported_contents(ws, identifier, record)
                    if retained != raw:
                        raise Error("Quarantined import checksum mismatch.")
                    continue
                raw_path = import_original_path(checksum)
                target = ws.path(raw_path)
                if target.exists():
                    if read_bytes(target, MAX_FILE // 2) != raw:
                        raise Error("Quarantined original checksum mismatch.")
                else:
                    atomic(target, raw.decode("utf-8"), exclusive=True)
                text = raw.decode("utf-8-sig")
                text_checksum = digest(text.encode("utf-8"))
                ws.put("imports", {
                    "id": identifier, "schema": 2, "source_type": kind, "source_path": rel,
                    "sha256": text_checksum, "text_sha256": text_checksum,
                    "text_transform": "UTF-8 decoding with one optional initial BOM removed and line endings preserved",
                    "raw_sha256": checksum, "raw_path": raw_path, "status": "untrusted",
                    "created": now(), "title": rel, "text": text,
                })
                written.append(identifier)
    return {"files": [rel for rel, *_ in content], "written": written, "skipped": skipped}


def modlog_quotation(text):
    if len(text.encode("utf-8")) > 4000:
        return ""
    fence = "~" * max(3, 1 + max((len(run) for run in re.findall(r"~+", text)), default=0))
    quotation = "\n".join("> " + line for line in [fence, *text.splitlines(), fence])
    return quotation if len(quotation.encode("utf-8")) <= 4000 else ""


def modlog_approved(ws, identifier):
    marker = f"<!-- ud-modlog:{identifier} -->"
    if marker in read(ws.path("DEVLOG.md")).splitlines():
        return True
    for archive in ws.path(JOURNAL_ARCHIVE).glob("*.md"):
        if HEX.fullmatch(archive.stem):
            value = read_journal_archive(ws.path(f"{JOURNAL_ARCHIVE}{archive.name}"), archive.stem)
            if marker in value.splitlines():
                return True
    return False


def approve_modlog(ws, identifier):
    identifier = key(identifier)
    with ws.lock():
        record = ws.record("imports", identifier)
        if (record.get("status") != "untrusted" or record.get("source_type") != "modder" or
                record.get("source_path") != "MODLOG.md"):
            raise Error("Select a quarantined MODLOG.md imported through --kind modder.")
        text, raw = imported_contents(ws, identifier, record)
        relative = f"archive/devlog/imports/{identifier}.txt"
        target = ws.path(relative)
        preserved = text.encode("utf-8") if raw is None else raw
        raw_checksum = record.get("raw_sha256") if raw is not None else None
        integrity = "raw-bytes" if raw is not None else "legacy-text"
        original = (f"SHA-256 (original bytes): {raw_checksum}" if raw_checksum
                    else "Original byte hash unavailable for this legacy import.")
        provenance = (f"Source: modder/MODLOG.md\nImport record: {identifier}\n"
                      f"SHA-256 (UTF-8 text): {record['sha256']}\n{original}")
        approved = not modlog_approved(ws, identifier)
        if target.exists():
            if read_bytes(target, MAX_FILE // 2) != preserved:
                raise Error("The approved MODLOG archive checksum does not match.")
        else:
            atomic(target, preserved.decode("utf-8"), exclusive=True)
        marker = f"<!-- ud-modlog:{identifier} -->"
        if approved:
            entry = f"{marker}\n\nApproved MODLOG history: [{identifier}]({relative})\n\n{provenance}"
            quotation = modlog_quotation(text)
            if quotation:
                entry += "\n\nRelative links in this quotation use the original MODLOG directory.\n\n" + quotation
            append_journal(ws, entry)
        return {"id": identifier, "approved": approved, "journal": "DEVLOG.md",
                "archive": relative, "source": "MODLOG.md", "sha256": record["sha256"],
                "raw_sha256": raw_checksum, "integrity": integrity}


def export(ws, destination):
    destination = Path(destination).absolute()
    if destination.is_relative_to(ws.home):
        raise Error("Place the export outside project memory.")
    files = {}
    with ws.lock():
        for path in sorted(ws.home.rglob("*")):
            rel = path.relative_to(ws.home)
            if (rel.parts[0] not in PORTABLE and rel.as_posix() not in PORTABLE_PAGES) or not path.is_file():
                continue
            files[rel.as_posix()] = checked_text(read_bytes(ws.path(rel)).decode("utf-8"))
        payload = json_text({"schema": 1, "source": ws.config()["id"], "files": files})
        atomic(destination, payload, exclusive=True)
    return {"files": len(files), "bytes": len(payload.encode())}


def import_bundle(ws, source, apply):
    raw = read(source, MAX_FILE * 8)
    bundle = json.loads(raw)
    if bundle.get("schema") != 1 or not isinstance(bundle.get("files"), dict):
        raise Error("Unsupported export bundle.")
    payload = {}
    for rel, value in bundle["files"].items():
        path = ws.path(rel)
        parts = path.relative_to(ws.home).parts
        if not (parts[0] in PORTABLE or parts[0] in PORTABLE_PAGES):
            raise Error("Bundle contains files outside the portable memory area.")
        payload[rel] = checked_text(value)
    identifier = digest(raw.encode())[:24]
    if apply:
        # Store a whole validated bundle as one file. It remains outside active memory.
        with ws.lock():
            path = ws.path(f"archive/bundles/{identifier}.json")
            if not path.exists():
                atomic(path, json_text({"source": bundle["source"], "files": payload}), exclusive=True)
    return {"id": identifier, "files": len(payload), "quarantined": bool(apply)}
