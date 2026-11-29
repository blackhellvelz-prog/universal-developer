"""Behavioral regressions for archive links and byte-exact imports."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote


ROOT = Path(__file__).resolve().parents[1]
BASELINE = os.environ.get("UD_AR_BASELINE_PYZ")
PREFIX = [sys.executable, "-B", BASELINE] if BASELINE else [sys.executable, "-B", "-m", "ud"]
BOM = b"\xef\xbb\xbf"


def sha(data):
    return hashlib.sha256(data).hexdigest()


class ArchiveBytesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ.get("UD_TEST_ROOT"))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.project = self.root / "fixture"
        self.project.mkdir()
        self.state = self.project / ".universal-developer"
        self.foreign = self.root / "foreign"
        self.foreign.mkdir()
        self.ud("init", "--name", "archive fixture")

    def ud(self, *args, ok=True):
        cmd = subprocess.run([*PREFIX, "--project", str(self.project), *map(str, args)],
                             cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False)
        if not ok:
            self.assertNotEqual(cmd.returncode, 0, cmd.stdout)
            self.assertIn("checksum", cmd.stderr.lower())
            return cmd
        self.assertEqual(cmd.returncode, 0, cmd.stderr)
        return json.loads(cmd.stdout)

    def compact(self):
        return self.state / self.ud("compact")["archive"]

    def archive_original(self, text):
        raw = text.encode("utf-8")
        directory = self.state / "archive/devlog"
        directory.mkdir(exist_ok=True, parents=True)
        path = directory / f"{sha(raw)}.md"
        path.write_bytes(raw)
        return path

    def assert_targets(self, containing, pairs):
        for destination, expected in pairs:
            with self.subTest(destination=destination):
                self.assertIn(destination, containing.read_text(encoding="utf-8"))
                path = unquote(destination.strip("<>").split("?", 1)[0].split("#", 1)[0])
                found = (containing.parent / path).resolve()
                self.assertEqual(found, expected.resolve())
                self.assertTrue(found.is_file(), str(found))

    def test_ar01_quotes_balanced_destinations_references_and_code(self):
        paren = self.project / "a(b).txt"
        spaced = self.project / "with spaces.txt"
        paren.write_text("fixture", encoding="utf-8")
        spaced.write_text("fixture", encoding="utf-8")
        sample = "\n".join([
            "> Quote [quote](PROJECT.md).",
            "Parentheses [paren](../a(b).txt).",
            "> [definition]: <../with spaces.txt?view=1#ref>",
            "[angle](<../with spaces.txt#inline>)",
            "[optional](../a(b).txt \"a title\")",
            "External [site](https://example.com/a(b)) and [self](#heading).",
            "Code: ``[inline](PROJECT.md) `literal` ``",
            "> ```md",
            "> [quoted-fence](PROJECT.md)",
            "> ```",
            "```md",
            "[fence](PROJECT.md)",
            "```",
        ])
        self.ud("log", sample)
        first = self.compact()
        self.assert_targets(first, [
            ("../../PROJECT.md", self.state / "PROJECT.md"),
            ("../../../a(b).txt", paren),
            ("<../../../with spaces.txt?view=1#ref>", spaced),
            ("<../../../with spaces.txt#inline>", spaced),
        ])
        archived = first.read_text(encoding="utf-8")
        for unchanged in ("[inline](PROJECT.md)", "[quoted-fence](PROJECT.md)", "[fence](PROJECT.md)",
                          "https://example.com/a(b)", "](#heading)", '"a title"'):
            self.assertIn(unchanged, archived)
        self.ud("log", "[next](PROJECT.md)")
        second = self.compact()
        self.assert_targets(second, [(first.name, first), ("../../PROJECT.md", self.state / "PROJECT.md")])
        self.assertEqual(self.ud("compact", "--repair-links")["repaired"], {})

    def test_ar01_automatic_rotation_and_modlog_source_quotation(self):
        body = "## From a foreign source\n\n[foreign](PROJECT.md)\n"
        (self.foreign / "MODLOG.md").write_text(body, encoding="utf-8")
        identifier, = self.ud("migrate", self.foreign, "--kind", "modder", "--apply")["written"]
        approved = self.ud("migrate-approve", identifier)
        self.ud("log", "> A local quotation [local](PROJECT.md).")
        for index in range(11):
            self.ud("log", f"Padding {index} " + "x" * 3500)
        candidates = list((self.state / "archive/devlog").glob("*.md"))
        containing, = [file for file in candidates if f"ud-modlog:{identifier}" in file.read_text(encoding="utf-8")]
        self.assert_targets(containing, [("../../PROJECT.md", self.state / "PROJECT.md"),
                                         (f"imports/{identifier}.txt", self.state / approved["archive"])])
        archived = containing.read_text(encoding="utf-8")
        self.assertIn("> [foreign](PROJECT.md)", archived)
        self.assertNotIn("[foreign](../../PROJECT.md)", archived)

    def test_ar01_explicit_legacy_repair_preserves_original_bytes(self):
        paren = self.project / "a(b).txt"
        paren.write_text("fixture", encoding="utf-8")
        first = self.archive_original("# Development journal\n\n## Previous entry\n\n"
                                      "> [summary](PROJECT.md)\n[artifact](../a(b).txt)\n")
        second = self.archive_original("# Development journal\n\n"
                                       f"Previous segment: [archive](archive/devlog/{first.name})\n")
        active = self.state / "DEVLOG.md"
        active.write_text("# Development journal\n\n"
                          f"Previous segment: [archive](archive/devlog/{second.name})\n", encoding="utf-8")
        originals = {path: path.read_bytes() for path in (first, second)}
        result = self.ud("compact", "--repair-links")
        new_first = first.parent / (result["repaired"][first.stem] + ".md")
        new_second = second.parent / (result["repaired"][second.stem] + ".md")
        self.assert_targets(new_first, [("../../PROJECT.md", self.state / "PROJECT.md"),
                                        ("../../../a(b).txt", paren)])
        self.assert_targets(new_second, [(new_first.name, new_first)])
        self.assert_targets(active, [(f"archive/devlog/{new_second.name}", new_second)])
        for path, raw in originals.items():
            self.assertEqual(path.read_bytes(), raw)
        self.assertIn(first.stem, new_first.read_text(encoding="utf-8"))
        self.assertEqual(self.ud("compact", "--repair-links")["repaired"], {})

    def test_ar01_legacy_modlog_quotation_uses_its_own_origin(self):
        identifier = "a" * 27
        active = self.state / "DEVLOG.md"
        original = (
            "# Development journal\n\n## Imported history\n\n"
            f"<!-- ud-modlog:{identifier} -->\n\n"
            f"Approved MODLOG history: [{identifier}](archive/devlog/imports/{identifier}.txt)\n\n"
            "Source: modder/MODLOG.md\n\n> Old [foreign](PROJECT.md).\n\n"
            "## Local follow-up\n\n> Local [current](PROJECT.md).\n"
        )
        imported = self.state / f"archive/devlog/imports/{identifier}.txt"
        imported.parent.mkdir(parents=True)
        imported.write_text("Original legacy import", encoding="utf-8")
        active.write_bytes(original.encode("utf-8"))
        rotated = self.compact()
        older = self.archive_original(original)
        active.write_bytes(
            f"# Development journal\n\nPrevious segment: [archive](archive/devlog/{older.name})\n".encode()
        )
        repaired = self.state / self.ud("compact", "--repair-links")["archive"]
        for page in (rotated, repaired):
            self.assert_targets(page, [("../../PROJECT.md", self.state / "PROJECT.md"),
                                       (f"imports/{identifier}.txt", imported)])
            self.assertIn("> Old [foreign](PROJECT.md).", page.read_text(encoding="utf-8"))
        self.assertEqual(older.read_bytes(), original.encode("utf-8"))

    def test_ar02_repair_rejects_a_tampered_replacement_before_switching_pointer(self):
        original = self.archive_original("# Development journal\n\n## Old entry\n\n"
                                         "> [project](PROJECT.md)\n")
        active = self.state / "DEVLOG.md"
        pointer = f"# Development journal\n\nPrevious segment: [archive](archive/devlog/{original.name})\n"
        active.write_bytes(pointer.encode("utf-8"))
        repaired = self.ud("compact", "--repair-links")
        derived = self.state / repaired["archive"]
        damaged = BOM + derived.read_bytes()
        derived.write_bytes(damaged)
        active.write_bytes(pointer.encode("utf-8"))
        self.ud("compact", "--repair-links", ok=False)
        self.assertEqual(active.read_bytes(), pointer.encode("utf-8"))
        self.assertEqual(derived.read_bytes(), damaged)
        self.assertEqual(sha(original.read_bytes()), original.stem)

    def test_ar02_archive_repair_rejects_bom_and_text_changes_without_writes(self):
        self.ud("log", "Original entry")
        archive = self.compact()
        original = archive.read_bytes()
        active = self.state / "DEVLOG.md"
        pointer = active.read_bytes()
        before = set(archive.parent.iterdir())
        for damaged in (BOM + original, original + b"\nchanged\n"):
            with self.subTest(damaged=damaged[:6]):
                archive.write_bytes(damaged)
                self.ud("compact", "--repair-links", ok=False)
                self.assertEqual(active.read_bytes(), pointer)
                self.assertEqual(archive.read_bytes(), damaged)
                self.assertEqual(set(archive.parent.iterdir()), before)

    def test_ar02_archive_reuse_rejects_bom(self):
        self.ud("log", "Repeated identical archive")
        active = self.state / "DEVLOG.md"
        original_active = active.read_bytes()
        archive = self.compact()
        changed = BOM + archive.read_bytes()
        archive.write_bytes(changed)
        active.write_bytes(original_active)
        self.ud("compact", ok=False)
        self.assertEqual(active.read_bytes(), original_active)
        self.assertEqual(archive.read_bytes(), changed)

    def test_ar02_import_preserves_distinct_original_bytes_after_source_goes_away(self):
        source = self.foreign / "MODLOG.md"
        text = "# History\n\nCaf\u00e9 and \u03bb.\n"
        variants = [text.encode("utf-8"), text.replace("\n", "\r\n").encode("utf-8"),
                    BOM + text.replace("\n", "\r\n").encode("utf-8")]
        records = []
        for raw in variants:
            source.write_bytes(raw)
            record_id, = self.ud("migrate", self.foreign, "--kind", "modder", "--apply")["written"]
            self.assertEqual(source.read_bytes(), raw)
            self.assertEqual(self.ud("migrate", self.foreign, "--kind", "modder", "--apply")["written"], [])
            records.append(record_id)
        self.assertEqual(len(set(records)), 3)
        source.unlink()
        for raw, identifier in zip(variants, records):
            approved = self.ud("migrate-approve", identifier)
            record = json.loads((self.state / f"records/imports/{identifier}.json").read_text(encoding="utf-8"))
            self.assertEqual(record["schema"], 2)
            self.assertEqual(record["raw_sha256"], sha(raw))
            self.assertEqual(record["text_sha256"], sha(raw.decode("utf-8-sig").encode("utf-8")))
            self.assertTrue(record["text_transform"])
            self.assertEqual(approved["raw_sha256"], sha(raw))
            self.assertEqual((self.state / approved["archive"]).read_bytes(), raw)
            self.assertFalse(self.ud("migrate-approve", identifier)["approved"])
        bundle = self.root / "bundle.json"
        self.ud("export", bundle)
        exported = json.loads(bundle.read_text(encoding="utf-8"))["files"]
        for raw, identifier in zip(variants, records):
            self.assertEqual(exported[f"archive/devlog/imports/{identifier}.txt"].encode("utf-8"), raw)

    def test_ar02_import_rejects_changed_approved_and_quarantined_copies(self):
        body = b"# History\nOriginal bytes.\n"
        (self.foreign / "MODLOG.md").write_bytes(body)
        identifier, = self.ud("migrate", self.foreign, "--kind", "modder", "--apply")["written"]
        approved = self.ud("migrate-approve", identifier)
        snapshot = self.state / approved["archive"]
        snapshot.write_bytes(BOM + body)
        active = self.state / "DEVLOG.md"
        pointer = active.read_bytes()
        self.ud("migrate-approve", identifier, ok=False)
        self.assertEqual(active.read_bytes(), pointer)
        snapshot.write_bytes(body)
        retained = self.state / "archive/imports" / f"{sha(body)}.txt"
        retained.write_bytes(body + b"changed")
        self.ud("migrate-approve", identifier, ok=False)
        self.ud("migrate", self.foreign, "--kind", "modder", "--apply", ok=False)
        self.assertEqual(active.read_bytes(), pointer)
        self.assertEqual(snapshot.read_bytes(), body)
        self.assertEqual(retained.read_bytes(), body + b"changed")

    def test_ar02_import_keeps_legacy_id_and_limitation(self):
        text = "# History\n\nOriginal BOM unknown.\n"
        checksum = sha(text.encode("utf-8"))
        identifier = sha(("modder\0MODLOG.md\0" + checksum).encode("utf-8"))[:27]
        record = self.state / f"records/imports/{identifier}.json"
        record.parent.mkdir(exist_ok=True, parents=True)
        payload = json.dumps({"id": identifier, "source_type": "modder", "source_path": "MODLOG.md",
                              "sha256": checksum, "status": "untrusted", "text": text})
        record.write_text(payload, encoding="utf-8")
        approval = self.ud("migrate-approve", identifier)
        self.assertEqual(approval["id"], identifier)
        self.assertEqual(approval["sha256"], checksum)
        self.assertIsNone(approval["raw_sha256"])
        self.assertEqual(approval["integrity"], "legacy-text")
        self.assertEqual((self.state / approval["archive"]).read_bytes(), text.encode("utf-8"))
        self.assertIn("Original byte hash unavailable", (self.state / "DEVLOG.md").read_text(encoding="utf-8"))
        self.assertEqual(record.read_text(encoding="utf-8"), payload)
