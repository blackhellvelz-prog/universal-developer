"""Project scope, bounded reads, atomic writes and cross-process coordination."""

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import ntpath
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
import subprocess
import tempfile
import time
import uuid


MEMORY = ".universal-developer"
MAX_FILE = 1_048_576
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|AKIA)[A-Za-z0-9_-]{16,}"
    r"|\bBearer +[A-Za-z0-9._~-]{12,}"
    r"|\b(?:api[_ -]?key|password|passwd|client_secret|access_token|secret_key)[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9_./+~-]{8,}"
    r"|https?://[^/\s:@]+:[^/\s@]+@",
    re.I,
)
PRIVATE = re.compile(r"(^\.env(?:\.|$)|^\.secrets?$|credentials|\.pem$|\.key$|^id_(?:rsa|ed25519)|^\.git$)", re.I)
SAFE_DOCS = {
    "PROJECT.md": "Purpose, stack and scope",
    "STATUS.md": "Current goal and next action",
    "DEVLOG.md": "Development journal",
    "HANDOFF.md": "Session handoff",
    "ROADMAP.md": "Milestones",
    "ARCHITECTURE.md": "Architecture",
    "USER_REQUIREMENTS.md": "Requirements → records/requirements/",
    "DECISIONS.md": "Decisions → records/decisions/",
    "FAILED_APPROACHES.md": "Failures → records/attempts/",
    "KNOWN_ISSUES.md": "Known issues",
    "TASKS.md": "Tasks → records/tasks/",
    "CONTEXT_INDEX.md": "Optional context topics and source references",
    "EVIDENCE.md": "Verification evidence → records/evidence/",
}
EDITABLE = {"PROJECT.md", "STATUS.md", "HANDOFF.md", "ROADMAP.md",
            "ARCHITECTURE.md", "KNOWN_ISSUES.md", "CONTEXT_INDEX.md"}
RECORDS = ("requirements", "decisions", "tasks", "attempts", "evidence", "knowledge", "specs", "imports")


class Error(Exception):
    """Report a user-correctable error."""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def unique():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:12]


def windows_reserved(name):
    # Apply Windows filename rules even when validating memory on a POSIX host.
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(name)
    return PureWindowsPath(name).is_reserved()


def key(value):
    if not isinstance(value, str) or not ID.fullmatch(value) or windows_reserved(value):
        raise Error("Invalid identifier.")
    return value


def checked_text(value, size=MAX_FILE):
    if not isinstance(value, str) or len(value.encode("utf-8")) > size:
        raise Error("Text exceeds the permitted size or is invalid.")
    if "\0" in value or SECRET.search(value):
        raise Error("Text contains a binary marker or a recognizable secret.")
    return value


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def safe_under(root, rel):
    name = str(rel).replace("\\", "/")
    parts = PurePosixPath(name).parts
    if (not parts or any(part in {"..", "/"} or ":" in part or part.endswith((".", " "))
                         or PRIVATE.search(part) or windows_reserved(part) for part in parts)):
        raise Error("Unsafe or private path.")
    current = root
    for part in parts:
        current = current / part
        reject_redirect(current)
    return current


def reject_redirect(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if (stat.S_ISLNK(info.st_mode) or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise Error("Symbolic links and redirected paths are outside the workspace contract.")


def read_bytes(path, limit=MAX_FILE):
    with path.open("rb") as stream:
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise Error(f"{path.name} exceeds the read limit.")
    return content


def read(path, limit=MAX_FILE):
    return read_bytes(path, limit).decode("utf-8-sig")


def atomic(path, value, *, exclusive=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    if exclusive and path.exists():
        raise Error(f"{path.name} already exists.")
    checked_text(value, MAX_FILE * 8)
    fd, name = tempfile.mkstemp(prefix=".ud-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(value.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive:
            try:
                os.link(name, path)
            except FileExistsError as exc:
                raise Error(f"{path.name} already exists.") from exc
        else:
            os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
    if os.name != "nt":
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


@contextmanager
def process_lock(path):
    reject_redirect(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt

            def lock_now():
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)

            def unlock():
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            def lock_now():
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)

            def unlock():
                fcntl.flock(stream, fcntl.LOCK_UN)
        deadline = time.monotonic() + 5
        while True:
            try:
                stream.seek(0)
                lock_now()
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise Error("The workspace or installation is busy. Retry shortly.") from exc
                time.sleep(0.05)
        try:
            yield
        finally:
            stream.seek(0)
            unlock()


class Workspace:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise Error("Project path must be a directory.")
        self.home = safe_under(self.root, MEMORY)

    @classmethod
    def locate(cls, root):
        start = Path(root).resolve(strict=True)
        for candidate in (start, *start.parents):
            try:
                (candidate / MEMORY).lstat()
            except (FileNotFoundError, NotADirectoryError):
                pass
            else:
                return cls(candidate)
            if (candidate / ".git").exists():
                break
        return None

    @classmethod
    def discover(cls, root):
        workspace = cls.locate(root)
        if workspace is None:
            raise Error("Project memory is missing. Run ud init or use --project.")
        workspace.config()
        return workspace

    def protect(self):
        for candidate in (self.root, *self.root.parents):
            if candidate.name.casefold() in {"universal-modder", "universal-modder-main"}:
                raise Error("Universal Modder directories are protected.")
            config = candidate / ".claude-plugin" / "plugin.json"
            if config.is_file() and config.stat().st_size < 65536:
                try:
                    name = json.loads(read(config)).get("name")
                except (ValueError, AttributeError):
                    continue
                if name == "universal-modder":
                    raise Error("Universal Modder directories are protected.")

    def path(self, rel):
        path = safe_under(self.home, rel)
        if path == self.home:
            raise Error("A memory file or subdirectory is required.")
        return path

    def config(self, *, required=True):
        path = self.path("project.json")
        try:
            info = path.lstat()
        except FileNotFoundError as exc:
            if not required:
                return None
            raise Error("Missing project.json. Run ud init to finish initialization.") from exc
        if not stat.S_ISREG(info.st_mode):
            raise Error("project.json must be a regular file.")
        cfg = json.loads(read(path))
        if not isinstance(cfg, dict) or cfg.get("schema") != 1 or not cfg.get("id"):
            raise Error("Unsupported project memory schema.")
        if not isinstance(cfg.get("active", True), bool):
            raise Error("The project activation flag must be a boolean.")
        return cfg

    def lock(self):
        self.protect()
        return process_lock(self.path("state.lock"))

    def init(self, name):
        checked_text(name, 512)
        with self.lock():
            if self.path("project.json").exists():
                return self.config()
            for filename, title in SAFE_DOCS.items():
                path = self.path(filename)
                if not path.exists():
                    suffix = f"\n{name}\n" if filename == "PROJECT.md" else ""
                    atomic(path, f"# {title}\n{suffix}", exclusive=True)
            ignored = self.path(".gitignore")
            if not ignored.exists():
                atomic(ignored, "/state.lock\n/index.sqlite*\n/checkpoints/\n/config-backups/\n/.ud-*\n", exclusive=True)
            cfg = {"schema": 1, "id": uuid.uuid4().hex, "name": name, "created": now(), "active": True}
            atomic(self.path("project.json"), json_text(cfg), exclusive=True)
            return cfg

    def edit(self, filename, value, expected=None):
        if filename not in EDITABLE:
            raise Error("Select an editable memory page.")
        checked_text(value)
        with self.lock():
            path = self.path(filename)
            if expected is not None and digest(path.read_bytes()) != expected:
                raise Error("Memory page changed. Read it again before updating.")
            atomic(path, value.rstrip() + "\n")

    def records(self, kind):
        if kind not in RECORDS:
            raise Error("Unknown record type.")
        for path in sorted(self.path(f"records/{kind}").glob("*.json")):
            key(path.stem)
            reject_redirect(path)
            yield json.loads(read(path))

    def record(self, kind, record_id):
        if kind not in RECORDS:
            raise Error("Unknown record type.")
        return json.loads(read(self.path(f"records/{kind}/{key(record_id)}.json")))

    def put(self, kind, record, *, exclusive=True):
        # Caller holds the project lock for read-modify-write.
        if kind not in RECORDS:
            raise Error("Unknown record type.")
        payload = checked_text(json_text(record), MAX_FILE)
        path = self.path(f"records/{kind}/{key(record['id'])}.json")
        atomic(path, payload, exclusive=exclusive)
        return record

    def git(self, *args):
        try:
            environment = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            environment["GIT_TERMINAL_PROMPT"] = "0"
            return subprocess.run(
                ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
                 "-C", str(self.root), *args],
                capture_output=True, timeout=25, check=False, env=environment,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return None

    def head(self):
        result = self.git("rev-parse", "HEAD")
        return result.stdout.decode("ascii").strip() if result and result.returncode == 0 else None

    def ref(self, path, start=None, end=None, symbol=None):
        target = safe_under(self.root, path)
        if target == self.root or not target.is_file():
            raise Error("Reference must name an existing project file.")
        if (start is None) != (end is None) or (start is not None and not 1 <= start <= end):
            raise Error("Provide a valid inclusive line range.")
        if start is not None:
            if end > len(read(target).splitlines()):
                raise Error("The referenced line range is outside the source.")
        with target.open("rb") as source:
            checksum = hashlib.file_digest(source, "sha256").hexdigest()
        return {"path": target.relative_to(self.root).as_posix(), "sha256": checksum,
                "start": start, "end": end, "symbol": symbol}

    def stale(self, ref):
        try:
            return self.ref(ref["path"])["sha256"] != ref["sha256"]
        except (Error, OSError):
            return True
