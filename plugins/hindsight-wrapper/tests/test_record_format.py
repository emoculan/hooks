import asyncio
import hashlib
import importlib.util
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock


spec = importlib.util.spec_from_file_location("api", Path(__file__).resolve().parents[1] / "memory_api_session.py")
api = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api)

SECTIONS = ("Amaç", "Mimari", "Giriş noktaları", "Çalıştırma", "Test/kalite",
            "Önemli kararlar", "Açık işler/riskler", "Tuzaklar")
BODY = "\n".join(f"{label}: Doğrulanmış örnek {n}." for n, label in enumerate(SECTIONS))


def render(text=BODY, key="project-scan"):
    return api.format_record({"content": text, "context": key}, Path("/private/DemoStation"))


class RecordLayoutTests(unittest.TestCase):
    def test_scan_title_and_order(self):
        record = render("\r\n".join(reversed(BODY.splitlines())))
        self.assertEqual(record["document_id"], f"project-scan-{date.today()}-demo-station")
        self.assertEqual(record["context"], record["document_id"])
        self.assertEqual(record["content"], "Proje: DemoStation — kök: .\n" + BODY)
        self.assertEqual(render(record["content"], record["context"]), record)
        self.assertNotIn("/private", record["content"])

    def test_missing_or_duplicate_or_unknown_sections_rejected(self):
        for body in (BODY.split("\n", 1)[1], BODY + "\nAmaç: Tekrar", BODY + "\nYanlış: ek",
                     BODY.rsplit(":", 1)[0] + ": ...", "Proje: Başka\n" + BODY):
            with self.subTest(body=body), self.assertRaises(ValueError):
                render(body)

    def test_reject_invalid_dates_projects_and_newlines(self):
        for key in ("project-scan-2026-02-29-demo-station", "project-scan-2026-01-05-other", "key\ntitle"):
            with self.assertRaises(ValueError):
                render(key=key)
        self.assertEqual(render(key="project-scan-2028-02-29-demo-station")["document_id"],
                         "project-scan-2028-02-29-demo-station")

    def test_note_is_concise_and_content_addressed(self):
        note = render("Önemli kararlar: Karar.\nAmaç: Gerekçe.", "ilke")
        self.assertEqual(note["content"], "Proje: DemoStation — kök: .\nKonu: ilke\nAmaç: Gerekçe.\nÖnemli kararlar: Karar.")
        self.assertEqual(note, render("Amaç: Gerekçe.\nÖnemli kararlar: Karar.", "ilke"))
        self.assertNotEqual(note["document_id"], render("Amaç: Yeni.", "ilke")["document_id"])
        self.assertIn("Bulgu: Önceki istemci.", render("Önceki istemci.", "uyumluluk")["content"])

    def test_parallel_changes_preserve_first_document_and_stable_retries(self):
        async def scenario():
            store = {}
            wrapper = api.SessionMemoryApi(None)
            async def lookup(bank, key):
                await asyncio.sleep(0)
                return store.get(key)
            wrapper.existing_scan = lookup

            async def retain(text):
                item = render(text)
                async def write():
                    await asyncio.sleep(0)
                    store[item["document_id"]] = {"original_text": item["content"]}
                await wrapper.forward_scan("fixture", item, write)
                return item["document_id"]

            changed = BODY + " Ek bilgi."
            first, second = await asyncio.gather(retain(BODY), retain(changed))
            self.assertNotEqual(first, second)
            self.assertEqual(first, await retain(BODY))
            self.assertEqual(second, await retain(changed))
            self.assertEqual(len(store), 2)
            self.assertEqual(store[first]["original_text"], render()["content"])
        asyncio.run(scenario())

    def test_exact_wire_id_validation_precedes_formatting(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp).resolve() / "DemoStation"
            project.mkdir()
            bank = "session-agent::" + hashlib.sha256(str(project).encode()).hexdigest()
            scope = {"type": "http", "path": f"/session-memory/v1/banks/{bank}/retain", "method": "POST"}
            calls = []

            async def app(scope, receive, send):
                request = await receive()
                calls.append(json.loads(request["body"])["items"][0])
                self.assertEqual(int(dict(scope["headers"])[b"content-length"]), len(request["body"]))
                await send({"type": "http.response.start", "status": 200, "headers": []})

            wrapper = api.SessionMemoryApi(app, {"HINDSIGHT_APPROVED_DIRS": tmp})
            wrapper.existing_scan = AsyncMock(return_value=None)

            async def post(text, tamper=False):
                raw = json.dumps([bank, "project-scan", text], ensure_ascii=False, separators=(",", ":"))
                item = dict(context="project-scan", content=text, tags=["session-agent"],
                            metadata={"source": "session-agent"},
                            document_id="session-agent-" + hashlib.sha256(raw.encode()).hexdigest())
                if tamper:
                    item["content"] += "changed"
                payload = {"project_dir": str(project), "async": False, "items": [item]}
                receive = AsyncMock(return_value={"type": "http.request", "body": json.dumps(payload).encode()})
                send = AsyncMock()
                await wrapper(scope, receive, send)
                return send.call_args_list[0].args[0]

            self.assertEqual(asyncio.run(post(BODY, True))["status"], 404)
            self.assertEqual(asyncio.run(post("Amaç: Eksik."))["status"], 422)
            wrapper.existing_scan.assert_not_called()
            response = asyncio.run(post(BODY))
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["content"], render()["content"])
            self.assertEqual(dict(response["headers"])[b"x-hindsight-document-id"].decode(), calls[0]["document_id"])


if __name__ == "__main__":
    unittest.main()
