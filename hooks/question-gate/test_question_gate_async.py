"""Exercise the real CLI and Codex hook boundary in a disposable CODEX_HOME."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(os.environ.get("QUESTION_GATE_SCRIPT", Path(__file__).with_name("question_gate.py")))
TITLE = "Hangi seçenek?"
NEXT = "Hangi dal?"


def reply(*items, call="call_fixture"):
    rows = [{"questionItemId": json.dumps(["request_user_input_async", call, i]),
             "question": title, "answer": answer} for i, (title, answer) in enumerate(items)]
    return "<send_user_message_question_reply>\n" + json.dumps(rows) + "\n</send_user_message_question_reply>"


class AsyncGateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.env = dict(os.environ, CODEX_HOME=tmp.name, CODEX_THREAD_ID="one",
                        HOME=tmp.name, USERPROFILE=tmp.name)

    def cli(self, *args, data=None, thread="one", code=0):
        proc = subprocess.run([sys.executable, "-I", "-S", str(SCRIPT), *args],
                              env=dict(self.env, CODEX_THREAD_ID=thread), timeout=5,
                              input=json.dumps(data) if data is not None else "",
                              text=True, capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode, code, proc.stderr)
        if code == 0:
            self.assertEqual(proc.stderr, "")
        return json.loads(proc.stdout) if proc.stdout else None

    def ask(self, *titles, **kwargs):
        args = ["ask", "--summary", "fixture"]
        for title in titles:
            args.extend(["--question", title])
        return self.cli(*args, **kwargs)

    def stop(self, session="one", active=False):
        return self.cli("stop", data={"session_id": session, "hook_event_name": "Stop",
                                      "stop_hook_active": active, "turn_id": "t"})

    def prompt(self, prompt, session="one"):
        self.assertIsNone(self.cli("clear", data={"session_id": session,
                          "hook_event_name": "UserPromptSubmit", "prompt": prompt}))

    def assert_blocked(self, active=False):
        result = self.stop(active=active)
        self.assertIsInstance(result, dict)
        self.assertEqual(result.get("decision"), "block")
        self.assertTrue(result.get("reason"))
        self.assertNotIn("systemMessage", result)
        return result["reason"]

    def assert_closed(self):
        self.assertFalse(self.cli("status")["pending"])
        self.assertIsNone(self.stop())
        self.assertIsNone(self.stop(active=True))

    def append(self, kind, **payload):
        path = self.home / "sessions/2026/12/27/rollout-example-one.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        event = {"timestamp": datetime.now(timezone.utc).isoformat(), "type": kind, "payload": payload}
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")

    def start_turn(self):
        self.append("session_meta", id="one", session_id="one")
        self.append("event_msg", type="task_started", turn_id="t")

    def opened(self, call, *titles):
        args = {"questions": [{"title": title, "options": ["Evet", "Hayır"]} for title in titles]}
        self.append("response_item", type="function_call", name="request_user_input_async",
                    call_id=call, arguments=json.dumps(args, ensure_ascii=False))
        self.append("event_msg", type="item_completed", turn_id="t")
        self.append("response_item", type="function_call_output", call_id=call,
                    output=json.dumps({"accepted": True}))

    def message(self, content, role="user"):
        self.append("response_item", type="message", role=role,
                    content=[{"type": "input_text", "text": content}])

    def test_async_reply_in_session_without_a_submit_hook(self):
        self.start_turn()
        self.ask(TITLE, NEXT)
        self.opened("call_fixture", TITLE, NEXT)
        self.assert_blocked()
        self.message("Çalışıyor musun?")
        self.message(reply((TITLE, "Evet"), (NEXT, "Hayır")), role="assistant")
        self.assert_blocked(active=True)
        self.message(reply((TITLE, "Evet"), (NEXT, "Hayır")))
        self.assertIsNone(self.stop(active=True))
        self.assert_closed()

    def test_async_old_call_and_partial_answer_do_not_complete_new_card(self):
        self.start_turn()
        self.opened("call_old", TITLE, NEXT)
        old = reply((TITLE, "Evet"), (NEXT, "Hayır"), call="call_old")
        self.message(old)
        self.ask(TITLE, NEXT)
        self.opened("call_new", TITLE, NEXT)
        self.message(old)
        self.message(reply((TITLE, "Evet"), call="call_new"))
        self.assert_blocked()
        self.message(reply((TITLE, "Hayır"), (NEXT, "Evet"), call="call_new"))
        self.assert_closed()

    def test_explicit_answer_no_warning_as_next_card_opens(self):
        self.start_turn()
        self.ask(TITLE)
        self.opened("call_first", TITLE)
        self.message(reply((TITLE, "Hayır"), call="call_first"))
        self.assert_closed()
        self.ask(TITLE)
        self.assert_blocked(active=True)
        self.opened("call_second", TITLE)
        self.message(reply((TITLE, "Evet"), call="call_second"))
        self.assert_closed()

    def test_every_stop_blocks_until_reply_including_continuations(self):
        self.ask()
        self.assert_blocked()
        self.assert_blocked(active=True)
        self.assert_blocked()
        self.prompt(reply((TITLE, "Hayır")))
        self.assert_closed()

    def test_other_messages_and_hook_continuation_are_not_answers(self):
        self.ask()
        reason = self.assert_blocked()
        for text in ("Durum nedir?", reason, "<hook_prompt>"+reason+"</hook_prompt>",
                     '{"accepted":true}', "", "Örnek: "+reply((TITLE, "Evet"))):
            self.prompt(text)
            self.assertTrue(self.cli("status")["pending"])
        self.assert_blocked(active=True)

    def test_session_only_or_incorrect_event_is_not_a_reply(self):
        self.ask()
        for payload in ({"session_id": "one"}, {"prompt": reply((TITLE, "x"))},
                        {"session_id": "one", "hook_event_name": "Stop", "prompt": reply((TITLE, "x"))}):
            self.cli("clear", data=payload)
            self.assertTrue(self.cli("status")["pending"])

    def test_empty_malformed_or_unidentified_answers_are_not_replies(self):
        self.ask()
        for prompt in (reply(), reply((TITLE, " ")), reply((TITLE, None)), reply((TITLE, False)),
                       reply((TITLE, "x"), call=""), "<send_user_message_question_reply>broken</send_user_message_question_reply>",
                       reply((TITLE, "x")).replace("request_user_input_async", "different_tool")):
            self.prompt(prompt)
            self.assertTrue(self.cli("status")["pending"])

    def test_separate_threads_and_duplicate_reply(self):
        self.ask()
        self.assertIsNone(self.stop("two"))
        self.ask(thread="two")
        self.prompt(reply((TITLE, "test"), call="call_other"), "two")
        self.prompt(reply((TITLE, "test"), call="call_other"), "two")
        self.assertIsNone(self.stop("two", active=True))
        self.assert_blocked()
        self.prompt(reply((TITLE, "other")))
        self.assert_closed()

    def test_wrong_card_partial_mixed_and_duplicate_replies_stay_pending(self):
        self.ask(TITLE, NEXT)
        pair = reply((TITLE, "1"), (NEXT, "2"))
        for prompt in (reply((TITLE, "1")), reply((TITLE, "1"), (NEXT, "")),
                       reply(("old", "1"), (NEXT, "2")), pair.replace("call_fixture", "other", 1),
                       pair.replace(", 1]", ", 0]")):
            self.prompt(prompt)
            self.assertTrue(self.cli("status")["pending"])
        self.prompt(pair)
        self.assert_closed()

    def test_three_answers_and_privacy(self):
        state = self.ask(TITLE, NEXT, "Son?")
        self.assertNotIn(TITLE, Path(state["state"]).read_text())
        self.prompt(reply((TITLE, "answer-private"), (NEXT, "2"), ("Son?", "3")))
        self.assert_closed()
        for p in self.home.rglob("*"):
            if p.is_file():
                self.assertNotIn(b"answer-private", p.read_bytes())

    def test_cancel_only_matches_failed_or_withdrawn_card(self):
        state = self.ask()
        self.assertIn("card_id", state)
        card = state["card_id"]
        self.cli("cancel", "--card-id", "not-current", "--reason", "tool-failed", code=2)
        self.assert_blocked()
        self.cli("cancel", "--card-id", card, code=2)
        self.assert_blocked()
        self.cli("cancel", "--card-id", card, "--reason", "tool-failed")
        self.assert_closed()
        second = self.ask()["card_id"]
        self.assertNotEqual(card, second)
        self.cli("cancel", "--card-id", card, "--reason", "user-cancelled", code=2)
        self.assert_blocked()
        self.cli("cancel", "--card-id", second, "--reason", "user-cancelled")
        self.assert_closed()

    def test_new_ask_does_not_overwrite_unanswered_card(self):
        first = self.ask()
        self.ask(code=2)
        self.assertEqual(self.cli("status")["card_id"], first["card_id"])
        self.assert_blocked()

    def test_no_automatic_release_for_old_record(self):
        state = self.ask()
        p = Path(state["state"])
        p.write_text(json.dumps({"summary": "old", "attempts": 8,
                                 "expires_at": "2020-01-01T00:00:00Z"}))
        self.assertTrue(self.cli("status")["pending"])
        self.assert_blocked(active=True)
        self.prompt(reply((TITLE, "test")))
        self.assert_closed()

    def test_duplicate_reply_cannot_dismiss_a_new_card_with_same_title(self):
        self.ask(TITLE)
        old = reply((TITLE, "first"))
        self.prompt(old)
        self.assert_closed()
        self.ask(TITLE)
        self.prompt(old)
        self.assert_blocked()
        self.prompt(reply((TITLE, "second"), call="new_call"))
        self.assert_closed()

    def test_valid_card_reply_does_not_race_with_stop(self):
        from concurrent.futures import ThreadPoolExecutor
        self.ask(TITLE)
        with ThreadPoolExecutor(max_workers=5) as pool:
            jobs = [pool.submit(self.stop) for _ in range(4)]
            jobs.append(pool.submit(self.prompt, reply((TITLE, "no"))))
            for job in jobs:
                job.result()
        self.assert_closed()

    def test_missing_id_and_invalid_questions_are_rejected(self):
        self.ask(thread="", code=2)
        self.ask("   ", code=2)
        self.ask(TITLE, NEXT, "A", "B", code=2)
        self.assert_closed()


if __name__ == "__main__":
    unittest.main()
