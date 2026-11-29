# Project memory and recovery

## Identity and scope

Each initialized root owns its `.universal-developer` directory and project ID. Automatic discovery respects repository boundaries. Worktrees and independently initialized clones can have separate memory. Shared use means opening the same checkout and memory with both clients.

The project keeps Markdown pages, requirements, tasks, decisions, specifications, knowledge, unsuccessful attempts, and evidence. Bounded context prioritizes applicable records. Scope conflicts and stale evidence appear in `ud audit`. Retired and superseded entries remain accessible in an explicitly historical view.

Check evidence with `ud tasks show ID` before relying on it. Link a new relevant rule with `ud tasks set ID --requirement RULE` and repeat the criterion if needed. The result applies to the recorded task and tested sources.

## Retrieve and resume

- `ud resume --task ID --budget 2400` selects scoped context.
- `ud search QUERY --task ID --result-characters 600` limits applicable results. Use `--history` with base search for historical records.
- `ud sessions context-budget 4000` configures the automatic packet's budget, within 512–12,000 Unicode characters. Follow full source pointers when a required record does not fit.
- `ud snippet PATH START END` reads a bounded workspace excerpt.
- Start read-only MCP with `ud --project ABSOLUTE_PROJECT_PATH mcp`. Search supports a task, mode, history, and result limits. MCP uses in-memory FTS without writing a disk index.

The baseline search works offline without embeddings. A corrupted persistent FTS index or unavailable compatible semantic vectors can fall back to base search. Check the diagnostic and reported mode.

## Capture and approval

Use `ud learn preview PATH --format notes --task ID` to review selected content. Add `--apply` to queue candidates. Plain conversation extraction is opt-in through `--heuristic` on supported sources. Review `ud learn queue`, approve grounded facts with `ud learn approve ID --text "Reviewed fact"`, and reject unsuitable entries. Record confirmed requirements through their dedicated command.

Native capture needs an explicitly enabled source for a supported host and matching project and session identity. Use `ud sessions capture-enable codex TRANSCRIPT_DIRECTORY` and select `--heuristic` only when desired. `ud sessions history` reports capture and checkpoint outcomes. Restored candidates still require review. Hook history, cursors, and transcript permissions are host-local and can be reconfigured.

## Recover and migrate

1. Inspect the project with `ud status`, `ud sessions history`, and `ud recover`.
2. Use `ud recover ID --materialize NEW_DIRECTORY` to inspect an intact snapshot separately. Match the application source revision.
3. Restore one editable page with `ud recover ID --apply STATUS.md`. UD keeps a backup of the replaced page.

The reader supports v1 and v2 manifests. Checkpoints containing capture candidates use v3. Keep the current reader available to restore those snapshots.

DEVLOG archives are digest-addressed. `ud compact --repair-links` can repair an older chain while retaining the original segments. Supported Markdown forms include relative inline and reference destinations, angle-bracketed paths, fragments, queries, and supported balanced parentheses. Code remains literal. Imported quotations retain their historical link base.

Preview a legacy journal with `ud migrate SOURCE --kind modder`. Use `--apply` to retain it in quarantine and `ud migrate-approve ID` after reviewing provenance. New imports preserve exact original bytes and a raw digest. Historical imports can retain only their older text representation.

Use `ud export PATH` for a reviewed portable bundle and `ud import PATH` to inspect it. Back up source files, archive history, and intentionally retained private records with your usual tools. A checkpoint has a narrower scope than a complete project backup.

[Archive link formats and legacy import compatibility](ARCHIVES.md)
