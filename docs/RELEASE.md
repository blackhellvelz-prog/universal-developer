# Build, verify, and roll back

## Build and check

Use Python 3.11 or later and Git. Node.js is needed only for repository automation tests.

```text
python -B tools/check_release.py
node --test .github/tests/pr-status.test.cjs
python -B tools/install.py build build/ud.pyz
```

Record the source revision and archive SHA-256. Use `Get-FileHash -Algorithm SHA256 build/ud.pyz` in PowerShell, `sha256sum build/ud.pyz` on Linux, or `shasum -a 256 build/ud.pyz` on macOS.

## Install verified bytes

```text
python -B tools/install.py install PATH_TO_PREFIX --artifact build/ud.pyz --sha256 ARCHIVE_SHA256
```

Add `PATH_TO_PREFIX` to the shell and agent's PATH. Windows uses `ud.cmd`. POSIX uses `ud`. Restart clients that need a fresh inherited PATH. Check `ud --version` and `ud doctor`, then resolve the launcher with `Get-Command ud -All` or `command -v ud`.

Update the same prefix with a verified replacement archive and its checksum. Use `python -B tools/install.py rollback PATH_TO_PREFIX` to recover the previous managed payload, or `python -B tools/install.py uninstall PATH_TO_PREFIX` to remove managed standalone files. Project adapters can be removed separately with `ud uninstall PLATFORM` from the relevant project. See the [plugin guide](PLUGIN.md) for Codex setup, updates, and rollback.

Review or export project memory before moving it. An installer changes program files. Project migrations require a separate choice.

## Publish a release

1. Confirm the repository, checked commit, version, and compatibility evidence. Keep old tags immutable.
2. Build once from the checked revision. Generate checksums and build the plugin package from the verified archive.
3. Record the final required hosted check. Verify installation and native behavior in each claimed environment.
4. Publish the tag and verified assets. Download them and check their digests and extracted artifact identity.
5. Issue a replacement release if a published package needs a correction.

[Project recovery](MEMORY.md) · [CI and branch protection](CI.md)
