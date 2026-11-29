# Optional integration assessment

Universal Developer runs with the Python standard library. Add an external tool in the host's per-project configuration only when a project needs its specific capability. Keep project rules, acceptance evidence, and resume state in Universal Developer.

| Candidate | Scope and fit | Operating cost and decision |
| --- | --- | --- |
| [Ultimate AI Starter Bundle](https://github.com/SenjuWoo/Ultimate-AI-Starter-Bundle) | Windows setup spanning several hosts. Its on-demand loading and optional tools informed distribution choices. MIT. | The installer covers a larger machine scope and can install build tools. Keep it separate and use the project-scoped Universal Developer installer. |
| [Serena](https://github.com/oraios/serena) | Language-server-backed symbol navigation and editing for MCP clients. SolidLSP is MIT and the application is GPL-3.0-or-later. | Requires a language server and a separately managed MCP process. Evaluate on a large repository with many symbol-navigation steps. Remove its per-project MCP entry to disable it. |
| [codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp) | Local code graph, source retrieval, and change-aware test selection. MIT. It serves code navigation alongside Universal Developer's decision history. | Requires a separately installed binary and a rebuildable project index. Evaluate its indexing time and precision on the project's language before enabling a host entry. |
| [Context7](https://github.com/upstash/context7) | Library documentation retrieval for clients including Codex and Antigravity. The published MCP source is MIT. | The hosted service has account and usage terms. A host entry sends library and documentation queries to that service. Check version accuracy on a real dependency before enabling it. Remove the entry to disconnect. |
| [Headroom](https://github.com/headroomlabs-ai/headroom) | Tool-output and history compression via a library, middleware, or proxy. Apache-2.0. | Adds processing and, in proxy mode, access to model traffic. Test preservation of project requirements, citations, and verification evidence before considering integration. Remove the wrapper or proxy to return to the original transport. |

This release ships no external integration or embedding generator. It can score compatible vectors supplied by the caller, with local text retrieval available whenever compatible vectors are absent. The comparison records local result sizes and times. It makes no projection about model quotas or token savings.
