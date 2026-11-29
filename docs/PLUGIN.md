# Universal Developer plugin

Universal Developer stores task context, verification results, and handoffs in project-local memory. It requires Python 3.11 or newer on the client's execution environment. No provider credentials or cloud service are required by the bundled CLI.

The package contains a local marketplace directory, the supported `.codex-plugin/plugin.json` manifest, four skills, lifecycle hook definitions, and the same `bin/ud.pyz` as the standalone release. The compatibility manifest is used to preserve hook discovery on the supported client. In the plugin folder, `BUILD.json` records the version, source commit, and executable SHA-256. The packaged CLI is available through the absolute path `python -B <plugin-root>/bin/ud.pyz`. On Windows the bundled `bin/ud.cmd` and `bin/ud.ps1` also work by absolute path. On macOS and Linux the bundled `bin/ud` wrapper expects `python3`.

## Install the plugin

1. Verify the downloaded archive against the release SHA-256. Extract it to a durable directory with `.agents/plugins/marketplace.json` at its root. Keep the directory available for upgrades and rollback.
2. Run `codex plugin marketplace add <absolute-marketplace-directory>` and then `codex plugin add universal-developer@universal-developer-releases`. This uses the invoking client's configuration and writes a cached plugin copy. Alternatively, select the registered marketplace in the supported desktop plugin browser.
3. Run `codex plugin list --marketplace universal-developer-releases --json` to inspect the installed plugin. Start a new session in the target project and select the applicable `ud-onboard`, `ud-resume`, `ud-deliver`, or `ud-learn` skill. Verify the SHA-256 of `bin/ud.pyz` inside the installed cache against `BUILD.json`.
4. Review the listed lifecycle commands through `/hooks` or the desktop hook review interface. Trust review is a separate client decision. A hook applies to UD project memory, and an existing managed project hook takes precedence. Initialize an unrelated project only after the user selects it for onboarding. Use `ud sessions context-budget CHARACTERS` to set a project character budget for automatic context.

Task notes, candidates, and checkpoints live in the project's `.universal-developer` directory. The plugin cache holds release files and can be replaced. Keep the working project's storage separate from the package directory.

## Diagnose, update, remove, or roll back

- Use `python -B <plugin-root>/bin/ud.pyz --version` to verify which executable is running. If lifecycle delivery is unavailable, run `ud resume` and `ud checkpoint` manually from the intended project with the packaged command. Inspect `ud recover` before restoring any file.
- Keep the verified previous release directory. When moving the catalog to a new release directory, run `codex plugin marketplace remove universal-developer-releases`, then add the new directory and reinstall the plugin. Verify the new cache bytes and review changed hooks when the client asks. For rollback, register the saved release directory using the same commands, then check the installed binary and review its hooks if the client asks.
- Remove the plugin with `codex plugin remove universal-developer@universal-developer-releases`. To unregister this dedicated source, use `codex plugin marketplace remove universal-developer-releases`. Project memory remains in the workspace. Remove separately installed project hooks only through the matching UD adapter and review edited files reported as conflicts.
- For a separate CLI prefix, `python -B tools/install.py install <prefix> --artifact <release.pyz> --sha256 <published-hash>` installs the exact verified bytes. `rollback <prefix>` restores the preceding owned generation and is repeatable. `uninstall <prefix>` removes owned active files. The installer retains rollback snapshots and preserves modified files and unrelated settings.

## Build the local marketplace

From the source checkout, create the executable with `python -B tools/install.py build <release.pyz>`. Use its observed SHA-256 and full source commit ID with:

```text
python -B tools/install.py package-codex <new-directory> --artifact <release.pyz> --sha256 <hash> --source-revision <commit>
```

Preserve hidden files when archiving the generated directory. The bundled skills are sourced from the verified executable and the hook configuration is generated from the same lifecycle adapter used by project-scoped hook installs.

The Antigravity integration uses the project adapter and the same CLI. No standalone Antigravity marketplace plugin is included. Use the read-only MCP server explicitly for a selected project by launching the packaged executable with `--project <project-root> mcp`.

[Plugin packaging](https://developers.openai.com/plugins/build/plugins) · [Hook review and trust](https://learn.chatgpt.com/docs/hooks) · [Antigravity plugin and hook contracts](https://antigravity.google/docs/build-plugins/)
