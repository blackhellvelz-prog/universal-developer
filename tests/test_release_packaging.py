"""Verify exact artifacts, rollback, and client-facing package paths."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from ud import __version__
from ud.adapters import SKILLS, hook_config


ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ReleasePackagingTest(unittest.TestCase):
    def setUp(self):
        lab = Path(os.environ.get("UD_TEST_ROOT", ROOT / "build"))
        lab.mkdir(parents=True, exist_ok=True)
        directory = tempfile.TemporaryDirectory(prefix="ud-release ", dir=lab)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.release = self.root / "verified.pyz"
        self.invoke("build", self.release)
        self.prefix = self.root / "installation with spaces"
        self.launcher_name = "ud.cmd" if os.name == "nt" else "ud"

    def invoke(self, *arguments, succeeds=True):
        result = subprocess.run([sys.executable, "-B", str(ROOT / "tools/install.py"), *map(str, arguments)],
                                cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0 if succeeds else 1, result.stdout + result.stderr)
        return result

    def install(self, artifact, expected=None, *, succeeds=True):
        return self.invoke("install", self.prefix, "--artifact", artifact, "--sha256", expected or sha(artifact),
                           succeeds=succeeds)

    def new_artifact(self):
        updated = self.root / "upgrade.pyz"
        shutil.copyfile(self.release, updated)
        with ZipFile(updated, "a") as archive:
            archive.writestr("release-fixture.txt", "A different approved archive")
        return updated

    def test_exact_artifact_install_upgrade_repeat_and_rollback(self):
        self.install(self.release)
        self.assertEqual((self.prefix / "ud.pyz").read_bytes(), self.release.read_bytes())
        updated = self.new_artifact()
        self.install(updated)
        self.install(updated)
        self.assertEqual(sha(self.prefix / "ud.pyz"), sha(updated))
        self.invoke("rollback", self.prefix)
        self.invoke("rollback", self.prefix)
        self.assertEqual(sha(self.prefix / "ud.pyz"), sha(self.release))
        launcher = self.prefix / self.launcher_name
        self.assertTrue(launcher.is_file())
        installed = subprocess.run([sys.executable, "-B", str(self.prefix / "ud.pyz"), "--version"],
                                   check=True, capture_output=True, text=True, timeout=15)
        self.assertEqual(installed.stdout.strip(), __version__)

    def test_hash_mismatch_and_unowned_files_leave_active_installation_untouched(self):
        self.prefix.mkdir()
        foreign = self.prefix / self.launcher_name
        foreign.write_bytes(b"foreign launcher")
        self.install(self.release, succeeds=False)
        self.assertEqual(foreign.read_bytes(), b"foreign launcher")
        self.assertFalse((self.prefix / "ud.pyz").exists())
        foreign.unlink()
        self.install(self.release)
        updated = self.new_artifact()
        bad = self.install(updated, "0" * 64, succeeds=False)
        self.assertIn("SHA-256", bad.stderr)
        self.assertEqual(sha(self.prefix / "ud.pyz"), sha(self.release))
        self.assertFalse((self.prefix / ".universal-developer-install-backups").exists())

    def test_legacy_receipt_and_uninstall_keep_user_changes(self):
        self.prefix.mkdir()
        legacy = self.prefix / "ud.pyz"
        shutil.copyfile(self.release, legacy)
        marker = self.prefix / ".universal-developer-install.json"
        marker.write_text(json.dumps({"ud.pyz": [sha(legacy)]}), encoding="utf-8")
        settings = self.prefix / "config.toml"
        settings.write_bytes(b"foreign = true\r\n")
        updated = self.new_artifact()
        self.install(updated)
        self.invoke("rollback", self.prefix)
        self.assertEqual(sha(legacy), sha(self.release))
        self.assertFalse((self.prefix / self.launcher_name).exists())
        self.install(updated)
        edited = self.prefix / self.launcher_name
        edited.write_bytes(b"owner modification")
        self.invoke("uninstall", self.prefix)
        self.invoke("uninstall", self.prefix)
        self.assertFalse(legacy.exists())
        self.assertEqual(edited.read_bytes(), b"owner modification")
        self.assertEqual(settings.read_bytes(), b"foreign = true\r\n")

    def test_marketplace_identity_skills_hook_paths_and_bytes(self):
        marketplace = self.root / "marketplace directory"
        revision = "a" * 40
        self.invoke("package-codex", marketplace, "--artifact", self.release, "--sha256", sha(self.release),
                    "--source-revision", revision)
        catalog = json.loads((marketplace / ".agents/plugins/marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(catalog["name"], "universal-developer-releases")
        plugin = marketplace / catalog["plugins"][0]["source"]["path"]
        manifest = json.loads((plugin / ".codex-plugin/plugin.json").read_text(encoding="utf-8"))
        self.assertFalse((plugin / "plugin.json").exists())
        self.assertEqual(manifest["name"], catalog["plugins"][0]["name"])
        self.assertEqual(manifest["version"], __version__)
        record = json.loads((plugin / "BUILD.json").read_text(encoding="utf-8"))
        self.assertEqual(record["source_revision"], revision)
        self.assertEqual(record["artifact"]["sha256"], sha(plugin / record["artifact"]["path"]))
        self.assertEqual((plugin / "bin/ud.pyz").read_bytes(), self.release.read_bytes())
        self.assertTrue((plugin / manifest["onboardingSkill"]).is_file())
        hooks = json.loads((plugin / manifest["hooks"]).read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(hooks.keys(), hook_config("codex")["hooks"].keys())
        handler = hooks["SessionStart"][0]["hooks"][0]
        command = handler["commandWindows" if os.name == "nt" else "command"]
        runtime = command.split(" _hook ", 1)[0] + " --version"
        response = subprocess.run(runtime, shell=True, cwd=self.root, capture_output=True, text=True, timeout=15,
                                  env={**os.environ, "PLUGIN_ROOT": str(plugin)})
        self.assertEqual(response.returncode, 0, response.stderr)
        self.assertEqual(response.stdout.strip(), __version__)
        with ZipFile(self.release) as archive:
            self.assertEqual({path.parent.name for path in plugin.glob("skills/*/SKILL.md")}, set(SKILLS))
            for skill in SKILLS:
                data = (plugin / "skills" / skill / "SKILL.md").read_bytes()
                self.assertEqual(data, archive.read(f"ud/data/skills/{skill}/SKILL.md"))
                self.assertIn(b"preferred language", data)


if __name__ == "__main__":
    unittest.main()
