"""Run the local and hosted release checks without contacting agent providers."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote, urlsplit
import zipfile


ROOT = Path(__file__).resolve().parents[1]
SKILLS = {"ud-onboard", "ud-resume", "ud-deliver", "ud-learn"}
PUBLIC_DOCS = (
    "README.md", "AGENTS.md", "CONTRIBUTING.md", "SECURITY.md", "CHANGELOG.md",
    "ARCHITECTURAL_DECISIONS.md", "THIRD_PARTY_NOTICES.md", "docs/CI.md",
    "docs/COMPATIBILITY.md", "docs/MEMORY.md", "docs/PLUGIN.md",
    "docs/REFERENCES.md", "docs/RELEASE.md", "docs/ARCHIVES.md", "docs/INTEGRATIONS.md",
)
WINDOWS_ONLY = "test_native_config_regression.NativeConfigRegressionTest.test_config_read_denied_reports_without_modifying_access_rights"
MARKDOWN_LINK = re.compile(r"(?<!!)\[[^\]\n]+\]\((<[^>\n]+>|[^()\s]+)(?:[ \t]+\"[^\"\n]+\")?\)")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def execute(*arguments, capture=False):
    output = subprocess.run(arguments, cwd=ROOT, check=True, timeout=60,
                            text=True, encoding="utf-8", capture_output=capture)
    return output.stdout.strip() if capture else None


def check_revision():
    expected = os.environ.get("UD_CI_EXPECTED_REVISION")
    result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True,
                            encoding="utf-8", capture_output=True, timeout=10)
    actual = result.stdout.strip()
    if expected:
        require(re.fullmatch(r"[0-9a-f]{40}", expected) and expected == actual,
                f"Expected revision {expected}, got {actual or 'no checkout'}.")
    print(f"Python {sys.version.split()[0]}. Checked revision {actual or 'source export'}.", flush=True)
    return actual


def check_docs(paths):
    for path in paths:
        text = path.read_text(encoding="utf-8")
        # Fence contents are program text, including illustrative links and commands.
        in_fence = False
        for line in text.splitlines():
            if line.lstrip().startswith((chr(96) * 3, "~~~")):
                in_fence = not in_fence
            if in_fence:
                continue
            for match in MARKDOWN_LINK.finditer(line):
                target = match.group(1).strip("<>")
                url = urlsplit(target)
                if url.scheme or url.netloc or not url.path:
                    continue
                resolved = (path.parent / unquote(url.path)).resolve()
                require(resolved.is_relative_to(ROOT) and resolved.exists(),
                        f"Invalid local documentation link in {path.relative_to(ROOT)}: {target}")


def check_sources():
    for directory in ("ud", "tools", "tests", "examples"):
        for path in sorted((ROOT / directory).rglob("*.py")):
            compile(path.read_bytes(), str(path), "exec")
    directory = ROOT / "ud" / "data" / "skills"
    paths = sorted(directory.glob("*/SKILL.md"))
    require({path.parent.name for path in paths} == SKILLS, "The source must contain exactly four UD skills.")
    for path in paths:
        text = path.read_text(encoding="utf-8")
        header = re.match(r"\A---\n(.*?)\n---\n", text, re.DOTALL)
        require(header and re.search(rf"^name: {path.parent.name}$", header.group(1), re.MULTILINE)
                and re.search(r"^description: \S", header.group(1), re.MULTILINE),
                f"Invalid skill metadata in {path.relative_to(ROOT)}.")
    check_docs([*(ROOT / name for name in PUBLIC_DOCS), *paths])


def check_tests(root):
    require(not os.environ.get("UD_AUDIT_PYZ"), "Clear UD_AUDIT_PYZ before validating current source.")
    os.environ["UD_TEST_ROOT"] = str(root)
    sys.path.insert(0, str(ROOT))
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    expected_skips = {WINDOWS_ONLY} if os.name != "nt" else set()
    actual_skips = {test.id() for test, _ in result.skipped}
    require(result.wasSuccessful(), "The regression suite failed.")
    require(result.testsRun >= 37, "The regression suite ran fewer tests than the reviewed baseline.")
    require(actual_skips == expected_skips,
            f"Unexpected skip inventory. Expected {sorted(expected_skips)}, got {sorted(actual_skips)}.")


def check_distribution(root, revision):
    artifact = root / "ud.pyz"
    installer = (sys.executable, "-B", str(ROOT / "tools" / "install.py"))
    execute(*installer, "build", str(artifact))
    with zipfile.ZipFile(artifact) as archive:
        require(archive.testzip() is None, "The executable archive is corrupt.")
        names = {name for name in archive.namelist() if not name.endswith("/")}
        sources = {path.relative_to(ROOT).as_posix() for path in (ROOT / "ud").rglob("*")
                   if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"}
        sources.update({"LICENSE", "THIRD_PARTY_NOTICES.md"})
        require(names == sources | {"__main__.py"}, "The executable archive contains unexpected members.")
        for name in sources:
            require(archive.read(name) == (ROOT / name).read_bytes(),
                    f"The executable archive diverges from the source at {name}.")
    version = execute(sys.executable, "-B", str(artifact), "--version", capture=True)
    require(re.fullmatch(r"\d+\.\d+\.\d+(?:-[a-zA-Z0-9.]+)?", version), "Invalid version in the executable archive.")
    checksum = hashlib.sha256(artifact.read_bytes()).hexdigest()
    verification = ("--artifact", str(artifact), "--sha256", checksum)

    prefix = root / "prefix with spaces"
    prefix.mkdir()
    foreign = prefix / "foreign.txt"
    foreign.write_bytes(b"Keep this unrelated file.\n")
    for _ in range(2):
        execute(*installer, "install", str(prefix), *verification)
        installed = prefix / "ud.pyz"
        require(installed.read_bytes() == artifact.read_bytes(), "The installer changed the verified archive.")
        require(execute(sys.executable, "-B", str(installed), "--version", capture=True) == version,
                "The installed archive did not report the built version.")
    execute(*installer, "uninstall", str(prefix))
    require(not installed.exists() and foreign.read_bytes() == b"Keep this unrelated file.\n",
            "Uninstall left the managed archive or modified an unmanaged file.")

    package = root / "package with spaces"
    execute(*installer, "package-codex", str(package), *verification, "--source-revision", revision or "0" * 40)
    plugin = package / "plugins" / "universal-developer"
    manifests = [path for path in plugin.rglob("plugin.json") if path.is_file()]
    require(len(manifests) == 1, "The Codex package must contain a single plugin manifest.")
    metadata = json.loads(manifests[0].read_text(encoding="utf-8"))
    require(metadata["name"] == "universal-developer" and metadata["version"] == version,
            "The Codex manifest does not identify the exact CLI version.")
    marketplace = json.loads((package / ".agents" / "plugins" / "marketplace.json").read_text(encoding="utf-8"))
    require(any(record.get("name") == metadata["name"] for record in marketplace["plugins"]),
            "The marketplace entry does not identify the packaged plugin.")
    require((plugin / "bin" / "ud.pyz").read_bytes() == artifact.read_bytes(),
            "The Codex package does not contain the exact verified CLI.")
    skills = {path.parent.name: path.read_bytes() for path in (plugin / "skills").glob("*/SKILL.md")}
    require(skills.keys() == SKILLS, "The Codex package must expose all four skills.")
    for name, value in skills.items():
        require(value == (ROOT / "ud" / "data" / "skills" / name / "SKILL.md").read_bytes(),
                f"The Codex package skill differs from the source at {name}.")


def main():
    workspace = Path(os.environ.get("UD_TEST_ROOT") or os.environ.get("RUNNER_TEMP") or ROOT / "build").resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    revision = check_revision()
    check_sources()
    with tempfile.TemporaryDirectory(prefix="ud-release-check-", dir=workspace) as temporary:
        directory = Path(temporary)
        tests = directory / "tests"
        tests.mkdir()
        check_tests(tests)
        check_distribution(directory, revision)
    print("All release checks passed.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        sys.exit(f"Release check failed. {error}")
