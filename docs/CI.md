# Continuous integration and pull requests

## Required checks

The `Universal Developer CI` workflow runs on pushes to `main` and on open, reopen, synchronize, and ready-for-review events. Jobs check out the exact pull-request head and compare the checkout to the event SHA. The maintainer reviews independent changes on the target branch before merging.

| Job | Runner |
| --- | --- |
| UD Linux 3.11 | Hosted Ubuntu, minimum Python |
| UD Linux 3.15 | Hosted Ubuntu, current stable Python series |
| UD Windows 3.11 | Hosted Windows, minimum Python |
| UD Windows 3.15 | Hosted Windows, current stable Python series |
| UD Required | Aggregate gate for all four jobs |

Each platform runs `python -B tools/check_release.py` and `node --test .github/tests/pr-status.test.cjs`. The suite checks memory, compatibility fixtures, archive and import behavior, skill metadata and links, exact artifact members, and launcher installation. Linux permits a named Windows-only byte-range locking skip. Other unexpected skips or failed and missing platform jobs fail the gate. A new run cancels an outdated run for the same pull request.

## Status feedback and permissions

CI uses a hosted runner and a read-only repository token. It has no repository secrets, and checkout credentials are not persisted. Preserve GitHub's external-contributor approval policy.

`Universal Developer PR Status` runs from the default branch after CI. It reads GitHub REST metadata with Actions read and Pull Requests write permissions. It performs no checkout or artifact download. It checks repository, workflow, run, attempt, and head SHA before posting. A newer revision, run, or attempt supersedes an older report.

One GitHub Actions comment shows the tested revision, pass/fail/skip information, a run link, and a next step for a failed or missing check. Managed `review:` labels flag memory, installation, automation, and public interfaces. Other labels remain under maintainer control. Inspect the reporter job if repository token permissions prevent updates.

## Maintainer setup

Require `UD Required` and conversation resolution on the default branch. Preserve protection against force pushes and deletion. Keep merge decisions with the maintainer and obtain independent review when available. The workflows do not approve, merge, or invoke an AI review service.

An internal verification PR exercises same-repository reporting. It does not establish external-fork permissions. For an external test, use a disposable fork, approve the run through GitHub where required, and verify the reporter on that PR.

Disable `Universal Developer PR Status` through the repository's **Actions** tab to pause feedback while retaining CI. If the gate changes, update the branch rule before removing the old check. Revalidate repository settings and a test PR after changes.
