"""Exercise the deployed CLI contract using only disposable Codex sessions."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

GATE = Path(__file__).with_name("question_gate.py")


class QuestionGateTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.env = dict(os.environ, CODEX_HOME=home.name, CODEX_THREAD_ID="thread-a")
        self.log = self.home / "sessions/2026/12/27/rollout-example-thread-a.jsonl"
        self.log.parent.mkdir(parents=True)
        self.append("session_meta", {"id": "thread-a", "session_id": "thread-a"})
        self.append("event_msg", {"type": "task_started", "turn_id": "turn-1"})

    def append(self, event, payload, timestamp=None):
        row = {"timestamp": timestamp or datetime.now(timezone.utc).isoformat(),
               "type": event, "payload": payload}
        with self.log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")

    def answer(self, *answers, turn="turn-1", timestamp=None):
        self.append("retained_context", {
            "type": "verified_answer", "turn_id": turn, "call_id": "exec-" + str(self.log.stat().st_size),
            "questions": [{"question": "Example", "answer": a} for a in answers],
        }, timestamp)

    def cli(self, *args, **payload):
        result = subprocess.run(
            [sys.executable, "-I", "-S", str(GATE), *args], env=self.env,
            text=True, input=json.dumps(payload), capture_output=True, check=True,
        )
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout) if result.stdout else None

    def ask(self, *extra):
        result = self.cli("ask", "--summary", "test", *extra)
        self.marker = Path(result["state"])
        self.assertTrue(self.marker.is_file())
        self.assertTrue(result["pending"])

    def stop(self, **extra):
        return self.cli("stop", hook_event_name="Stop", session_id="thread-a", **extra)

    def test_stop_recognizes_answer_without_a_new_prompt(self):
        self.ask()
        self.assertEqual(self.stop()["decision"], "block")
        self.answer("private-answer", "second")
        self.assertIsNone(self.stop(turn_id="turn-1", transcript_path=str(self.log),
                                    stop_hook_active=True))
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.cli("status"), {"pending": False})

    def test_status_and_repeated_cards_use_a_fresh_boundary(self):
        self.answer("old")
        self.ask()
        self.assertTrue(self.cli("status")["pending"])
        self.answer("first")
        self.assertEqual(self.cli("status"), {"pending": False})
        self.assertFalse(self.marker.exists())
        self.ask()
        self.assertTrue(self.cli("status")["pending"])
        self.answer("second")
        self.assertIsNone(self.stop())

    def test_expired_legacy_markers_and_arguments_do_not_release_a_question(self):
        self.ask("--expires-minutes", "1")
        value = json.loads(self.marker.read_text())
        self.assertNotIn("expires_at", value)
        self.marker.write_text(json.dumps({"summary": "old", "attempts": 20,
            "created_at": "2001-01-01T00:00:00Z", "expires_at": "2001-01-02T00:00:00Z"}))
        self.assertTrue(self.cli("status")["pending"])
        self.assertEqual(self.stop()["decision"], "block")
        self.assertTrue(self.marker.exists())

    def test_empty_partial_stale_and_text_results_are_not_answers(self):
        self.ask()
        self.answer()
        self.answer(" ")
        self.answer("one", "")
        self.answer(None)
        self.answer("private-answer", turn="turn-2")
        self.answer("private-answer", timestamp="2001-01-02T00:00:00Z")
        self.append("response_item", {"type": "custom_tool_call_output",
            "output": '{"answers":{"x":{"answers":["private-answer"]}}}'})
        with self.log.open("ab") as stream:
            stream.write(b'broken row\n{"type":"retained_context"')
        self.assertEqual(self.stop()["decision"], "block")
        self.assertNotIn("private-answer", self.marker.read_text())
        self.assertTrue(self.cli("status")["pending"])
        with self.log.open("ab") as stream:
            stream.write(b"\n")
        self.answer("valid")
        self.assertIsNone(self.stop())

    def test_different_session_path_header_and_turn_cannot_clear(self):
        self.ask()
        original = self.log
        self.log = original.with_name("rollout-example-thread-b.jsonl")
        self.append("session_meta", {"id": "thread-b"})
        self.answer("other")
        self.assertEqual(self.stop(transcript_path=str(self.log))["decision"], "block")
        self.assertIsNone(self.cli("clear", session_id="thread-b"))
        self.assertTrue(self.marker.is_file())
        self.log = original
        self.answer("valid")
        self.assertEqual(self.stop(turn_id="turn-2")["decision"], "block")
        self.log.write_text(self.log.read_text().replace("thread-a", "thread-b"))
        self.assertTrue(self.cli("status")["pending"])

    def test_missing_log_keeps_waiting_and_adapter_prompt_still_works(self):
        self.log.unlink()
        self.ask()
        self.assertEqual(self.stop()["decision"], "block")
        self.assertEqual(json.loads(self.marker.read_text())["attempts"], 1)
        self.assertEqual(self.stop(stop_hook_active=True)["decision"], "block")
        self.assertEqual(self.stop()["decision"], "block")
        self.assertTrue(self.cli("status")["pending"])
        self.assertIsNone(self.cli("clear", hook_event_name="UserPromptSubmit", session_id="thread-a",
                                   prompt="progress update"))
        self.assertTrue(self.marker.exists())
        self.assertIsNone(self.cli("clear", hook_event_name="UserPromptSubmit", session_id="thread-a",
                                   cwd="/project", directory="/project", message_id="m", prompt="answer"))
        self.assertFalse(self.marker.exists())
        self.assertIsNone(self.stop())

    def async_call(self):
        self.append("response_item", {"type": "function_call", "call_id": "call-current",
            "name": "request_user_input_async",
            "arguments": json.dumps({"questions": [{"title": "One?"}, {"title": "Two?"}]})})
        self.append("response_item", {"type": "function_call_output", "call_id": "call-current",
            "output": json.dumps({"accepted": True})})

    def reply(self, call="call-current", titles=("One?", "Two?")):
        rows = [{"questionItemId": json.dumps(["request_user_input_async", call, i]),
                 "question": title, "answer": "private-answer"}
                for i, title in enumerate(titles)]
        return "<send_user_message_question_reply>\n" + json.dumps(rows) + "\n</send_user_message_question_reply>"

    def test_async_call_can_only_be_resolved_by_its_complete_user_reply(self):
        self.ask("--question", "One?", "--question", "Two?")
        self.async_call()
        self.assertEqual(self.stop(stop_hook_active=True)["decision"], "block")
        for text in (self.reply("call-other"), self.reply(titles=("One?",)), self.reply(titles=("Two?", "One?"))):
            self.append("response_item", {"type": "message", "role": "user",
                "content": [{"type": "input_text", "text": text}]})
        self.append("response_item", {"type": "message", "role": "assistant",
            "content": [{"type": "input_text", "text": self.reply()}]})
        self.assertTrue(self.cli("status")["pending"])
        self.append("response_item", {"type": "message", "role": "user",
            "content": [{"type": "input_text", "text": self.reply()}]})
        self.assertIsNone(self.stop())
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.cli("status")["pending"])
        for path in self.marker.parent.iterdir():
            self.assertNotIn(b"private-answer", path.read_bytes())

    def test_prompt_arriving_before_transcript_flush_requires_a_matching_call(self):
        self.ask()
        self.async_call()
        for text in (self.reply("stale"), "unrelated", self.reply(titles=("One?",))):
            self.cli("clear", session_id="thread-a", prompt=text)
            self.assertTrue(self.marker.exists())
        self.cli("clear", session_id="thread-a", prompt=self.reply())
        self.assertFalse(self.marker.exists())

    def test_native_titles_and_question_count_if_requested(self):
        self.ask("--question", "Çok\nsatırlı", "--question", "Çok\nsatırlı")
        self.answer("one")
        self.assertTrue(self.cli("status")["pending"])
        self.append("retained_context", {"type": "verified_answer", "turn_id": "turn-1",
            "call_id": "wrong", "questions": [{"question": "Different", "answer": "a"}] * 2})
        self.assertTrue(self.cli("status")["pending"])
        self.append("retained_context", {"type": "verified_answer", "turn_id": "turn-1",
            "call_id": "right", "questions": [{"question": "Çok\nsatırlı\nOptions", "answer": "a"}] * 2})
        self.assertFalse(self.cli("status")["pending"])

    def test_replaced_transcript_and_outside_file_are_not_authoritative(self):
        self.ask()
        self.answer("valid")
        outside = self.home / self.log.name
        self.log.rename(outside)
        self.assertEqual(self.stop(transcript_path=str(outside))["decision"], "block")
        self.log.write_bytes(outside.read_bytes())
        self.assertTrue(self.cli("status")["pending"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
