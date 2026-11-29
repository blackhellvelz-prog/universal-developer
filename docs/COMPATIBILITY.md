# Host compatibility

All clients can use the manual workflow against the same accessible checkout. Run `ud resume` at the start of work and leave `ud handoff --text "Next action"` and a checkpoint before changing environments. Enable optional hooks only for a project with initialized UD memory.

| Integration | Entry point | Configured boundaries | Evidence and fallback |
| --- | --- | --- | --- |
| Codex | Local plugin or `ud install codex --hooks` | Session start, prompt submission, compaction, stop, interrupt, and session end where provided | Tests validate plugin layout, CLI identity, and synthetic lifecycle payloads. See release notes for current native coverage |
| Antigravity IDE and CLI | `ud install antigravity --hooks` or `ud install antigravity-cli --hooks` | Session start, pre-invocation, and stop | The reviewed 1.0 Windows IDE baseline exercised live hooks in an isolated workspace. See release notes for this build. Use manual recovery when registration or root selection is unavailable |
| Claude Code | `ud install claude-code --hooks` | Session start, stop, compaction, and session end | The regression suite exercises managed configuration and synthetic payloads. Use manual recovery for events outside native validation |
| Gemini CLI, OpenCode, and Cursor | Host-specific `ud install PLATFORM` | Procedural skills | Use `ud resume` and `ud checkpoint` explicitly |

Inspect generated configuration with `ud adapter-config PLATFORM`. A project hook that calls `ud` uses the standalone launcher on the host's PATH. Windows uses a Windows launcher. The packaged Codex hook resolves the CLI from the installed plugin root and defers to an already-managed project adapter for that event.

Mount one UD project in Antigravity or establish an unambiguous host working directory. A missing, disabled, or ambiguous root can leave a hook without a packet. A damaged configuration reports a diagnostic without writing to a neighboring project. An unchanged packet is skipped in the same session unless a supported boundary requires delivery.

Automatic transcript capture requires an explicitly configured supported host and matching source identity. Other clients can use a supported selected file. Externally supplied vector retrieval remains optional.

[Plugin setup](PLUGIN.md) · [Manual recovery](MEMORY.md) · [Release checks](RELEASE.md)
