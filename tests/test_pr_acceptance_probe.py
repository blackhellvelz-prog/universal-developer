"""Deliberate failure used to verify the public pull-request reporter."""

import unittest


class PullRequestReporterAcceptance(unittest.TestCase):
    def test_reporter_runs_the_test_suite_for_the_current_revision(self):
        self.assertEqual("deliberate red result", "green result")
