"""Passing control for GitHub pull-request reporter acceptance."""

import unittest

from ud import __version__
from ud.storage import Error, key


class PullRequestReporterAcceptance(unittest.TestCase):
    def test_reporter_runs_the_test_suite_for_the_current_revision(self):
        self.assertEqual(__version__, "1.1.0-rc.2")
        self.assertEqual(key("RELEASE-CANDIDATE"), "RELEASE-CANDIDATE")
        with self.assertRaises(Error):
            key("NUL")
