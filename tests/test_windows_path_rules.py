"""Check portable path validation across supported Python versions."""

from pathlib import Path
import unittest

from ud.storage import Error, key, safe_under


class WindowsPathRulesTest(unittest.TestCase):
    def test_windows_device_names_are_invalid_on_every_host(self):
        for name in ("CON", "nul", "Com1", "LPT9"):
            with self.subTest(identifier=name), self.assertRaisesRegex(Error, "Invalid identifier"):
                key(name)
            with self.subTest(path=name), self.assertRaisesRegex(Error, "Unsafe or private path"):
                safe_under(Path("memory"), f"archive/{name}.md")

        self.assertEqual(key("NUL-safe"), "NUL-safe")
        self.assertEqual(
            safe_under(Path("memory"), "archive/nul-safe.md"),
            Path("memory/archive/nul-safe.md"),
        )
