# OpenChamber adapter and OpenCode context delivery

2026-12-28 · Implementation, independent review and verification · Hooks PR 1 · Passed

The [test log](tests.log) records the failing baseline, final commands and exit codes. Only disposable sessions and synthetic prompts were used. The machine-specific adapter, its backups, trace files and service data stay private. This change requires a separate installation. See [staging and rollback](../../../hooks/agent-memory/OPERATIONS.md#openchamber-ve-opencode-arasında-mesaj-bağlamı).

## Findings

The old adapter suite expected automatic Stop transcripts, a turn cache, a settings overlay, a different Hindsight entry point and suppression of graph context when the vendor plugin exists. The old reader test expected a single hook. Current contracts use explicit retention, the MJS helper, graph deduplication on the request, and cleanup during compaction. The new tests verify those behaviors, including the absence of transcript capture.

The discrepancies exposed runtime defects. A different queued message could receive the latest context. Empty and synthetic submissions consumed the first prompt's additions. A late opt-out or session role change could leave memory in an existing record or a reused draft. A relative directory could be resolved against the wrong process directory. Independent review reproduced stale and duplicated additions on the same draft. Re-review cleared both cases after the replacement and concurrency tests passed.

| Change | Verification |
| --- | --- |
| [Publisher](../../../hooks/agent-memory/install/openchamber-context.py.inc) and [installer](../../../hooks/agent-memory/install/prepare-openchamber-hook-outcomes.py) | [19 adapter cases](../../../hooks/agent-memory/tests/verify_openchamber_adapter.py) and [11 integration checks](../../../hooks/agent-memory/tests/verify_openchamber_hook_outcomes.py). Both reviewed source versions produced the same adapter. A repeated application changed no files. |
| [Reader](../../../hooks/agent-memory/install/model-context.mjs) and [installer](../../../hooks/agent-memory/install/prepare-openchamber-cbm-context.py) | [Draft and compaction checks](../../../hooks/agent-memory/tests/model-context-acceptance.mjs) covered mismatched IDs, unavailable session data, directory changes, out-of-order callbacks, retries, equal human text and missing state. |
| [MCP format test](../../../plugins/hindsight-wrapper/tests/record-format.test.mjs) and [worktree ownership](../../../plugins/hindsight-wrapper/tests/session-memory.test.mjs) | The original test approved its working directory while Git resolved a different common root. The test now creates its own project. The linked directory alone still grants no access to its owner. |
| Connected systems | All 220 underlying cases passed, including the graph case in its own empty cache. An isolated PostgreSQL and local no-LLM service exercised the installed helpers with the candidate adapter and reader across all 16 configured event pairs. |
| OpenCode 2.6.7 | A separate real process used a loopback test provider, a synthetic tool and a stand-in for the vendor subprocess. Before and after the tool, each request carried one graph note. After moving the session and opting out, both requests had zero old notes and zero memory, one new note and one guard. The real graph CLI was exercised separately. |

The two runtime runs are local acceptance evidence. They did not send prompts to a live user session or an external provider. The fixtures use generated test data. No memory migration, branch integration or service restart is part of these tests.
