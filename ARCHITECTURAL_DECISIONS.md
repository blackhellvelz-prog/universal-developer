# Architecture decisions

## ADR-01. Portable file-based memory

A project owns its `.universal-developer` directory. Markdown holds editable pages. Structured JSON holds scoped requirements, specifications, tasks, knowledge, and evidence. Local locks and atomic replacement coordinate writes. Git remains under the user's control. SQLite is a rebuildable index.

## ADR-02. Bounded packets and freshness

Context prioritizes the active task, applicable mandatory requirements, and source pointers. Budgets count Unicode characters. Source fingerprints show when evidence no longer matches the tested inputs. Historical state and withdrawn decisions remain available with scope and status.

## ADR-03. Local operation and explicit authority

The runtime uses Python 3.11 or later and the standard library. Git enables repository-aware behavior. Client-specific lifecycle handling stays in adapters. Imports and retrieved notes carry provenance and cannot confer permission.

## ADR-04. Task coordination

Dependencies are considered before assigning work. Owners and status transitions are explicit. Worktrees are created only through an explicit command. Recorded commands, criteria, and source identity let a reviewer reproduce evidence.

## ADR-05. Licensing and host claims

The original implementation uses the MIT license. The local workflow works without external index services or embedding providers. Host compatibility claims distinguish a native trial, deterministic tests, and documented interfaces.

## ADR-06. Reviewed session capture

Selected exports and opt-in native capture can create local candidates. Approval keeps source provenance and applicable scope. Draft candidates and untrusted external text remain separate from default retrieval.

## ADR-07. Durable checkpoints and archives

Checkpoints use immutable contents with a SHA-256 manifest and a latest pointer. The reader supports older checkpoint schemas. A restore writes to a separate project or updates one editable page with a backup. DEVLOG repairs can create a replacement chain while preserving original segments.

[Memory and recovery](docs/MEMORY.md) · [Compatibility](docs/COMPATIBILITY.md)
