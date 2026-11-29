# Contributing

Report bugs with a small synthetic project, the exact UD and client versions, and the observed result. Keep user records, credentials, private transcripts, and full session logs out of public reports.

## Local check

Use Python 3.11 or later and Git. Node.js 18 or later is used only for PR reporter tests.

```text
python -B tools/check_release.py
node --test .github/tests/pr-status.test.cjs
```

The release check creates disposable fixtures below `build/` or `UD_TEST_ROOT`. It compiles the code, checks public documentation links and skill metadata, runs regressions, verifies archive contents, and exercises installation using the verified bytes. The reporter tests use mocked REST responses.

## Review

Explain the user-visible behavior, the reproduction, and the exact revision that passed. Use a deterministic regression test for a defect. For native behavior, include the client version, observed event, tested scope, and fallback. Distinguish a mocked hook invocation from a live event.

Review changes to persistent schemas, evidence validity, imports and provenance, install ownership, executable artifacts, host contracts, and workflow permissions. Include migration or compatibility notes for storage changes. Use a disposable test project instead of a real user's working project.

The status workflow reports checks and review areas. The maintainer reviews changes and decides whether to merge. [CI behavior](docs/CI.md)
