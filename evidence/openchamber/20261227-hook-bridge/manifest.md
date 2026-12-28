# OpenChamber hook integration checks

2026-12-27 · Implementation and verification · OpenChamber hook adapter, Codebase Memory and memory warnings · Passed.

The candidate used the same Agent Memory, Hindsight, Question Gate and Repo Guard sources as the local memory baseline at `5de7c65`, plus only this integration change. The four shared files were checked against their original base and the new baseline. The Hindsight client retained the newer record-format handling.

| Scope | Source and test | Result |
| --- | --- | --- |
| Optional memory errors | [Agent Memory](../../../hooks/agent-memory/src/agent_memory/hooks.py#L174), [Hindsight](../../../plugins/hindsight-wrapper/codex-hook.mjs#L32) | Three Agent Memory cases and one Hindsight case passed. The adapter opts in to fixed warnings. |
| First project recall | [Client](../../../plugins/hindsight-wrapper/memory-client.mjs#L56) and [tests](../../../plugins/hindsight-wrapper/tests/session-memory.test.mjs#L145) | Eleven session-memory cases passed. Only a verified response naming the missing project bank resolves as empty. |
| Current directory and context | [Reader](../../../hooks/agent-memory/install/model-context.mjs#L200), [reader update](../../../hooks/agent-memory/install/prepare-openchamber-cbm-context.py), [OpenCode 2 update](../../../hooks/agent-memory/install/prepare-opencode-cbm-v2.py#L38) | Eight Python cases and both Node callback fixtures passed, including directory changes and retries. |
| OpenChamber adapter | [Upgrade](../../../hooks/agent-memory/install/prepare-openchamber-hook-outcomes.py#L19) and [isolated tests](../../../hooks/agent-memory/tests/verify_openchamber_hook_outcomes.py) | Eleven checks passed, including the actual copied memory helpers and Question Gate. |
| Codex card lifecycle | [Question Gate](../../../hooks/question-gate/README.md) | All 26 cases passed. |

[Command log and exit codes](tests.log). Each command exited 0. Tests used disposable homes, mock network responses and synthetic sessions. No live memory records were changed. The adapter fixture uses a private pre-upgrade source. The Codebase Memory fixture uses the reviewed generated source and the candidate produced by the guarded update utility. Set `PRE_UPGRADE_ADAPTER`, `VENDOR_ORIGINAL` and `VENDOR_PREPARED` to private copies before reproducing the commands. Their contents are excluded from the log.

This source commit does not install, restart or publish anything. A source rollback can revert this integration commit while retaining the memory baseline. Restoring any installed reader or adapter is a separate operation using its matching private backup.
