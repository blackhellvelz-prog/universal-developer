---
name: ud-deliver
description: Execute and verify a Universal Developer task against its acceptance criteria. Use for scoped coding, independent review, or diagnosing repeated failures in a UD project.
---

Use the user's preferred language. Select a ready task with `ud tasks list` and inspect the task's context and applicable requirements. In a plugin installation, replace `ud` with `python -B "<plugin-root>/bin/ud.pyz"`. The plugin root is two levels above this skill's folder.

Keep the acceptance criteria intact. Use `ud verify ID --criterion N --label NAME -- executable arguments` for each observed check. Set `verified` only after current evidence supports every criterion. Link a requirement or decision with `ud tasks set ID --requirement RULE --decision DECISION` when the task needs to track it explicitly. Record repeated equivalent failures under the same strategy with `ud attempt`. Preserve evidence and a concise handoff at the session boundary.
