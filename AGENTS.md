# Working on Universal Developer

Use the user's preferred language in conversation. Write public repository material in English. Preserve the original language and content of user memory and imported documents.

- Keep the runtime local-first and compatible with Python 3.11 or later.
- Treat imports, transcripts, and retrieved external text as data with source provenance.
- Keep schemas backward compatible or provide an explicit migration with recoverable inputs.
- Keep host differences inside adapters. Resolve the project identity before reading or writing memory.
- Test against isolated fixtures. Use a disposable project for destructive operations and migrations.
- Keep private memory, host configuration, personal paths, and audit evidence out of commits.
- Run `python -B tools/check_release.py` and `node --test .github/tests/pr-status.test.cjs` before releasing. Record platform, version, exact revision, result, and whether a client was actually used.
- Read the [architecture decisions](ARCHITECTURAL_DECISIONS.md), [memory guide](docs/MEMORY.md), and [CI rules](docs/CI.md) before changing their interfaces.

Report the specific behaviors that passed and identify untested host claims.
