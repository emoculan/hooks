# Question Gate verification

2026-12-27 · Implementation and verification · Codex card recognition and indefinite waiting · Passed.

The original gate expired questions and relied on a new prompt for cleanup. The [hook](../../../hooks/question-gate/question_gate.py) now checks the matching session, the position recorded at dispatch and the card contents. See lines 155–291 for receipt matching and 300–353 for state transitions. A per-session lock serializes updates. An unanswered card remains pending across elapsed time and repeated Stop events. Neither dispatch nor a user's refusal authorizes an action. The [CLI tests](../../../hooks/question-gate/test_question_gate.py) include mismatched sessions, expired legacy markers, stale and incomplete answers, multiple questions, a replaced transcript and the adapter boundary.

| Check | Result | Evidence |
| --- | --- | --- |
| Initial reproduction using the first seven CLI scenarios on the original script | Exit 1, six scenarios failed | [gate.log](gate.log) |
| `python3 -I -S -B -m unittest discover -s hooks/question-gate -p 'test_question_gate*.py' -v` on Python 3.14.10, including 16 companion cases in the separately maintained `test_question_gate_async.py` | Exit 0, 26 passed | [gate.log](gate.log) |
| Installed `ask --summary … --question …`, a real `request_user_input_async` card, two manual `stop` invocations before the reply, then `status` and two more `stop` invocations | Exit 0, no manual clear. The pending file disappeared before status ran. The receipt matched the original card. | [live.log](live.log) |
| Read-only replay of five earlier `request_user_input` intervals from the same Codex session using the installed parser | Exit 0, four complete answers recognized and one unanswered window kept pending | [live.log](live.log) |
| `python3 -I -S -B hooks/agent-memory/tests/verify_openchamber_hook_outcomes.py --adapter <pre-upgrade-adapter>` using a private, pre-upgrade fixture and disposable home | Exit 0, including OpenChamber Stop observation and prompt handling | [adapter.log](adapter.log) |
| `cmp` against the installed hook, `git diff --check -- hooks/question-gate/`, and final `status` | Exit 0, identical copies and no pending test | [live.log](live.log) |

For a live retest, follow the [agent workflow](../../../hooks/question-gate/README.md) in a disposable Codex thread. While the card is open, invoke the installed Stop handler with that thread's session and transcript, once with each value of `stop_hook_active`. Verify a block each time. Submit the card in Codex. Confirm the matching pending file is gone and both Stop invocations are silent. Do not log the user's answer or the transcript. The live test preceded an EOF whitespace cleanup. The full suite and replay ran again on the final copy.

Codex's local event format is client-dependent. Elapsed time cannot release a question. Command execution timeouts still apply to individual hook processes. No native client binary, memory database, shared hook registration, branch pointer or upstream ref was changed. The active script can be restored from its private pre-change backup under `$CODEX_HOME/hooks/question-gate/backups/` after checking the deployed hash and coordinating the matching agent instructions. Restore only the hook file, preserving pending sessions and receipts.

Final script SHA-256 `df05c73842f2c90dee0a92678bfc494492bfac911ad24a594529211a2669302b`.
