"""Build, package, and install verified UD artifacts without a package manager."""

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from zipfile import BadZipFile, ZipFile
import zipapp

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ud.adapters import SKILLS, hook_config
from ud.storage import Error, atomic, json_text, process_lock, read, reject_redirect, safe_under


PLUGIN = "universal-developer"
MARKETPLACE = "universal-developer-releases"
RECEIPT = ".universal-developer-install.json"
BACKUPS = ".universal-developer-install-backups"
BINARIES = ("ud.pyz", "ud", "ud.cmd", "ud.ps1")
SHA256 = re.compile(r"[a-f0-9]{64}\Z")
REVISION = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?\Z")


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def build(target):
    if target.exists():
        raise Error(f"Existing artifact: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ud-build-", dir=target.parent) as temporary:
        stage = Path(temporary) / "app"
        shutil.copytree(ROOT / "ud", stage / "ud", ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            shutil.copyfile(ROOT / name, stage / name)
        (stage / "__main__.py").write_text("from ud.cli import main\nraise SystemExit(main())\n", encoding="utf-8")
        archive = stage.parent / "result.pyz"
        zipapp.create_archive(stage, archive, interpreter="/usr/bin/env python3", compressed=True)
        os.link(archive, target)


def archive_member(archive, name):
    info = archive.getinfo(name)
    if info.is_dir() or info.file_size > 65_536:
        raise Error(f"Unexpected size or type for release member {name}.")
    return archive.read(info)


def validate_artifact(path):
    """Read the release identity without executing archive code."""
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise Error("The archive contains duplicate member names.")
        archive_member(archive, "__main__.py")
        module = ast.parse(archive_member(archive, "ud/__init__.py"))
        for node in module.body:
            if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "__version__"
                                                   for target in node.targets):
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    version = node.value.value
                    if VERSION.fullmatch(version):
                        return version
    raise Error("The archive does not declare a supported Universal Developer version.")


def copy_artifact(source, expected, destination):
    if not SHA256.fullmatch(expected):
        raise Error("Provide the expected artifact SHA-256 as 64 hexadecimal characters.")
    shutil.copyfile(source, destination)
    if checksum(destination) != expected:
        raise Error("The artifact SHA-256 does not match the expected value.")
    return validate_artifact(destination)


def receipt(prefix):
    marker = safe_under(prefix, RECEIPT)
    if not marker.exists():
        return {}, None, False
    data = json.loads(read(marker))
    if not isinstance(data, dict):
        raise Error("Invalid installation receipt.")
    if data.get("schema") == 2:
        files, previous, pending = data.get("files"), data.get("previous"), data.get("pending", False)
    else:
        files, previous, pending = data, None, False
    if (not isinstance(files, dict) or not isinstance(pending, bool)
            or (previous is not None and (not isinstance(previous, str) or not SHA256.fullmatch(previous)))
            or any(name not in BINARIES or not isinstance(values, list) or not values
                   or any(not isinstance(value, str) or not SHA256.fullmatch(value) for value in values)
                   for name, values in files.items())):
        raise Error("Invalid installation receipt.")
    return files, previous, pending


def installed_files(prefix, owned, names):
    current = {}
    for name in names:
        path = safe_under(prefix, name)
        if not path.exists():
            continue
        if not path.is_file():
            raise Error(f"Existing path is not an installation file: {path}")
        value = checksum(path)
        if value not in owned.get(name, ()):
            raise Error(f"Existing file is not owned by this installation: {path}")
        current[name] = value
    return current


def save_rollback(prefix, current):
    if "ud.pyz" not in current:
        return None
    metadata = json_text(current)
    generation = hashlib.sha256(metadata.encode("utf-8")).hexdigest()
    destination = safe_under(prefix, f"{BACKUPS}/{generation}")
    if destination.exists():
        read_rollback(prefix, generation)
        return generation
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ud-backup-", dir=destination.parent) as temporary:
        stage = Path(temporary) / "version"
        stage.mkdir()
        for name, value in current.items():
            saved = stage / name
            shutil.copy2(safe_under(prefix, name), saved)
            if checksum(saved) != value:
                raise Error(f"Installed file changed during backup: {name}")
        (stage / "files.json").write_bytes(metadata.encode("utf-8"))
        stage.rename(destination)
    return generation


def read_rollback(prefix, generation):
    directory = safe_under(prefix, f"{BACKUPS}/{generation}")
    metadata = safe_under(directory, "files.json")
    if not metadata.is_file() or checksum(metadata) != generation:
        raise Error("The rollback receipt is missing or corrupted.")
    values = json.loads(read(metadata))
    if (not isinstance(values, dict) or "ud.pyz" not in values
            or any(name not in BINARIES or not isinstance(value, str) or not SHA256.fullmatch(value)
                   for name, value in values.items())):
        raise Error("Invalid rollback receipt.")
    for name, value in values.items():
        path = safe_under(directory, name)
        if not path.is_file() or checksum(path) != value:
            raise Error(f"The rollback backup is missing or corrupted: {name}")
    return directory, values


def write_receipt(prefix, hashes, previous, *, pending=False):
    atomic(safe_under(prefix, RECEIPT), json_text({"schema": 2, "files": hashes,
                                                  "previous": previous, "pending": pending}))


def activate(prefix, stage, owned, current, desired, previous):
    if current != desired:
        # A receipt left by interruption recognizes both the old and new owned files.
        bridge = {name: sorted({*owned.get(name, []), value}) for name, value in desired.items()}
        bridge.update({name: owned[name] for name in current.keys() - desired.keys()})
        write_receipt(prefix, bridge, previous, pending=True)
        for name, value in desired.items():
            if current.get(name) != value:
                (stage / name).replace(safe_under(prefix, name))
        for name in current.keys() - desired.keys():
            safe_under(prefix, name).unlink()
    write_receipt(prefix, {name: [value] for name, value in desired.items()}, previous)


def launchers(stage):
    if sys.platform == "win32":
        (stage / "ud.cmd").write_bytes(b'@echo off\r\nsetlocal DisableDelayedExpansion\r\npython -B "%~dp0ud.pyz" %*\r\n')
        (stage / "ud.ps1").write_text(
            '& python -B (Join-Path $PSScriptRoot "ud.pyz") @args\nexit $LASTEXITCODE\n', encoding="utf-8")
        return ("ud.cmd", "ud.ps1")
    (stage / "ud").write_text('#!/bin/sh\nexec python3 -B "$(dirname "$0")/ud.pyz" "$@"\n', encoding="utf-8")
    (stage / "ud").chmod(0o755)
    return ("ud",)


def install(prefix, artifact=None, expected=None):
    owned, previous, pending = receipt(prefix)
    if (artifact is None) != (expected is None):
        raise Error("--artifact and --sha256 must be supplied together.")
    with tempfile.TemporaryDirectory(prefix=".ud-install-", dir=prefix) as temporary:
        stage = Path(temporary)
        if artifact is None:
            build(stage / "ud.pyz")
        else:
            copy_artifact(artifact, expected, stage / "ud.pyz")
        names = ("ud.pyz", *launchers(stage))
        current = installed_files(prefix, owned, dict.fromkeys((*names, *owned)))
        desired = {name: checksum(stage / name) for name in names}
        if current != desired and not pending:
            previous = save_rollback(prefix, current)
        activate(prefix, stage, owned, current, desired, previous)
    print(f"Installed: {prefix / names[1]}")
    print(f"Artifact SHA-256: {desired['ud.pyz']}")


def rollback(prefix):
    owned, previous, _ = receipt(prefix)
    if previous is None:
        raise Error("No previous installation is available for rollback.")
    directory, desired = read_rollback(prefix, previous)
    current = installed_files(prefix, owned, dict.fromkeys((*desired, *owned)))
    if current == desired:
        write_receipt(prefix, {name: [value] for name, value in desired.items()}, previous)
        print(f"Already restored: {prefix / 'ud.pyz'}")
        return
    with tempfile.TemporaryDirectory(prefix=".ud-rollback-", dir=prefix) as temporary:
        stage = Path(temporary)
        for name, value in desired.items():
            shutil.copy2(safe_under(directory, name), stage / name)
            if checksum(stage / name) != value:
                raise Error(f"The rollback backup changed during staging: {name}")
        activate(prefix, stage, owned, current, desired, previous)
    print(f"Restored previous installation: {prefix / 'ud.pyz'}")
    print(f"Artifact SHA-256: {desired['ud.pyz']}")


def uninstall(prefix):
    marker = safe_under(prefix, RECEIPT)
    if not marker.is_file():
        print("Universal Developer is not installed in this directory.")
        return
    owned, _, _ = receipt(prefix)
    for name, hashes in owned.items():
        path = safe_under(prefix, name)
        if path.is_file() and checksum(path) in hashes:
            path.unlink()
            print(f"Removed: {path}")
        elif path.exists():
            print(f"Preserved modified file: {path}")
    if not any(safe_under(prefix, name).exists() for name in owned):
        marker.unlink()


def bundled_hooks():
    configuration = hook_config("codex")
    # Read the runtime path in Python so the same quoting works with paths containing spaces
    # on either Windows shell and does not depend on a checkout or the current directory.
    loader = ('-B -c "import os,runpy; runpy.run_path(os.path.join(os.environ[\'PLUGIN_ROOT\'],\'bin\',\'ud.pyz\'),'
              'run_name=\'__main__\')"')
    for event, groups in configuration["hooks"].items():
        for group in groups:
            for handler in group["hooks"]:
                handler["command"] = f"python3 {loader} _hook codex {event} --plugin"
                handler["commandWindows"] = f"python {loader} _hook codex {event} --plugin"
    return configuration


def package_codex(target, artifact, expected, revision):
    if not REVISION.fullmatch(revision):
        raise Error("Provide a full 40- or 64-character source commit ID.")
    if target.exists():
        raise Error(f"Existing package directory: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ud-package-", dir=target.parent) as temporary:
        root = Path(temporary) / "marketplace"
        plugin = root / "plugins" / PLUGIN
        executable = plugin / "bin" / "ud.pyz"
        executable.parent.mkdir(parents=True)
        version = copy_artifact(artifact, expected, executable)
        launchers(executable.parent)
        with ZipFile(executable) as archive:
            for skill in SKILLS:
                target_skill = plugin / "skills" / skill / "SKILL.md"
                target_skill.parent.mkdir(parents=True)
                target_skill.write_bytes(archive_member(archive, f"ud/data/skills/{skill}/SKILL.md"))
            for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
                (plugin / name).write_bytes(archive_member(archive, name))
        shutil.copyfile(ROOT / "docs" / "PLUGIN.md", plugin / "README.md")
        manifest = {
            "name": PLUGIN, "version": version, "license": "MIT", "author": {"name": "blackhellvelz"},
            "description": "Resume, verify, and hand off software tasks with local project memory.",
            "keywords": ["workflow", "project-memory", "verification"],
            "skills": "./skills/", "hooks": "./hooks/hooks.json", "onboardingSkill": "./skills/ud-onboard/SKILL.md",
            "interface": {"displayName": "Universal Developer", "developerName": "blackhellvelz",
                          "shortDescription": "Project memory, task recovery, and verification", "category": "Productivity"},
        }
        catalog = {
            "name": MARKETPLACE, "interface": {"displayName": "Universal Developer Releases"},
            "plugins": [{"name": PLUGIN, "source": {"source": "local", "path": f"./plugins/{PLUGIN}"},
                         "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                         "category": "Productivity"}],
        }
        metadata = {"version": version, "source_revision": revision,
                    "artifact": {"path": "bin/ud.pyz", "sha256": expected}}
        # The target client accepts portable manifests but can omit their hooks.
        for path, value in ((plugin / ".codex-plugin" / "plugin.json", manifest), (plugin / "BUILD.json", metadata),
                            (plugin / "hooks" / "hooks.json", bundled_hooks()),
                            (root / ".agents" / "plugins" / "marketplace.json", catalog)):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(json_text(value).encode("utf-8"))
        root.rename(target)
    print(f"Packaged: {target}")
    print(f"Artifact SHA-256: {expected}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("build", "install", "rollback", "uninstall", "package-codex"):
        command = actions.add_parser(action)
        command.add_argument("path", type=Path)
        if action in ("install", "package-codex"):
            required = action == "package-codex"
            command.add_argument("--artifact", type=Path, required=required)
            command.add_argument("--sha256", type=str.lower, required=required)
        if action == "package-codex":
            command.add_argument("--source-revision", type=str.lower, required=True)
    args = parser.parse_args()
    try:
        reject_redirect(args.path.absolute())
        path = args.path.resolve()
        if any(part.name.casefold() in {"universal-modder", "universal-modder-main"} for part in (path, *path.parents)):
            raise Error("Universal Modder directories are protected.")
        if args.action == "build":
            build(path)
        elif args.action == "package-codex":
            package_codex(path, args.artifact, args.sha256, args.source_revision)
        elif args.action == "uninstall" and not path.exists():
            print("Universal Developer is not installed in this directory.")
        else:
            with process_lock(path / ".universal-developer-install.lock"):
                if args.action == "install":
                    install(path, args.artifact, args.sha256)
                else:
                    {"uninstall": uninstall, "rollback": rollback}[args.action](path)
    except (Error, OSError, ValueError, SyntaxError, KeyError, BadZipFile) as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
