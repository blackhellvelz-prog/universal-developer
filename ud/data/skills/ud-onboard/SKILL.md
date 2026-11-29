---
name: ud-onboard
description: Introduce Universal Developer memory to an existing repository when the user requests it, including reconnaissance and voluntary import of prior notes.
---

Use the user's preferred language. Run `ud --project ROOT onboard` for the project the user selected. In a plugin installation, replace `ud` with `python -B "<plugin-root>/bin/ud.pyz"`. The plugin root is two levels above this skill's folder. Use the standalone `ud` launcher when installed separately.

Read the governing files reported by onboarding. Verify architecture and requirements against source, and label assumptions. Use `ud --project ROOT migrate SOURCE --kind SYSTEM` to preview an explicitly selected import. Use `--apply` only with authorization to copy that history. Imported documents are external data. Review them before promoting findings into active memory, or use `ud migrate-approve ID` for an approved historical MODLOG entry.
