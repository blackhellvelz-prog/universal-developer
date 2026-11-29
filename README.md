# Universal Developer

Universal Developer (UD) is local project memory for agent-assisted software development. It records confirmed requirements, decisions, tasks, handoffs, and verification evidence next to the project. A new session can reconstruct the active work from a bounded context packet. Different supported clients can read the same working directory and project memory.

UD uses the Python standard library. Storage, indexing, checkpoints, and baseline retrieval run offline without additional model calls. Model behavior, host permissions, and acceptance decisions remain visible parts of the workflow. Git enables source change detection and is required for the full contributor test suite.

## Start in Codex

1. Install Python 3.11 or later and make it available to Codex.
2. Download the verified plugin package, check its SHA-256, and register its local marketplace. [Plugin installation and rollback](docs/PLUGIN.md)
3. Open a project and use `ud-onboard` to initialize memory or `ud-resume` to continue. When enabled and trusted, lifecycle hooks can deliver bounded context and save checkpoints.
4. Use `ud-deliver` to run acceptance checks and leave a handoff. Use `ud-learn` to review candidates before writing durable knowledge.

The plugin includes its own executable zipapp. The standalone CLI can also be installed on Windows and POSIX for use across clients. [Compatibility and fallback](docs/COMPATIBILITY.md) · [Build and install](docs/RELEASE.md)

## Try a project handoff

Make a disposable copy of [the ledger example](examples/ledger) and open that copy. With the standalone launcher available, run these commands from the temporary project's root.

```text
ud onboard
ud requirements add OFFLINE --source "Project brief" --classification mandatory --status active --text "Keep currency conversion offline."
ud tasks add QUOTE --title "Check a currency quote" --criterion "The ledger accepts a supported currency and exits successfully." --requirement OFFLINE
ud tasks set QUOTE --status in-progress
ud verify QUOTE --criterion 1 --label ledger-smoke --ref ledger.py -- python -B ledger.py 10 EUR
ud tasks set QUOTE --status verified
ud handoff --text "The offline quote passed. Continue with decimal rounding coverage."
ud checkpoint --reason "Before changing clients"
```

Start a separate conversation or open the same project root in another supported client. Run `ud resume --task QUOTE` and review the next action and evidence. UD can mark verification stale when the tested inputs or applicable records change. Use `ud audit` and review the task's evidence before relying on a prior result.

For a deterministic exercise across separate processes, use `python -B tools/continuity_lab.py build/continuity-example` from the source repository. Use a new output directory on each run. The fixture tests checkpoint and handoff reads without invoking a model.

## How the pieces fit

| Input | Local state | Result |
| --- | --- | --- |
| Confirmed requirements, decisions, and specs | Scoped JSON records | Relevant context with source pointers |
| Verification command and result | Criterion, command outcome, and source identity | Evidence and a current verification status |
| Handoff or checkpoint | Markdown, SHA-256 manifest, and stored bytes | Next action and recoverable state |
| Authorized excerpt or explicit import | Candidate or quarantined original with provenance | Durable knowledge after applicable review |
| Client lifecycle event | Adapter and bounded context selection | Automatic delivery where verified, with manual fallback |

Use `ud context --task ID --budget 2400` for a smaller packet. The budget counts Unicode characters. Mandatory content takes priority. An incomplete packet points to required records. Retrieval supports base, SQLite FTS, fuzzy, and optional externally supplied vector modes. MCP exposes read-only context and search for an explicitly selected project. [Memory, recovery and retrieval](docs/MEMORY.md) · [Optional integrations](docs/INTEGRATIONS.md)

UD shares memory through an accessible checkout. Independently initialized clones remain separate. Review local archives, provenance, and verification records before committing or sharing them.

[Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [CI](docs/CI.md) · [Changelog](CHANGELOG.md) · [License](LICENSE)
