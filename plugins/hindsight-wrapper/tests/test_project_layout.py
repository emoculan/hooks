import asyncio
from datetime import date
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import memory_api_session as api
from project_layout import assignments, historical, normalize_scan, digest, verify_target
sys.path.pop(0)


class LayoutTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.project = self.root / "demo"
        self.project.mkdir()
        self.env = {"HINDSIGHT_PROJECT_COLLECTION": str(self.root), "HINDSIGHT_APPROVED_DIRS": str(self.root)}
        self.plan = {"root": str(self.root), "projects": {"coding-agent::demo": "demo"},
                     "retire": {"coding-agent::gone": "gone"}}

    def test_migration_requires_the_verified_local_cluster(self):
        from unittest.mock import Mock
        with patch.dict("os.environ", {"HOME": str(self.root)}):
            data = self.root / ".pg0/instances/hindsight/data"
            data.mkdir(parents=True)
            cursor = Mock()
            expected = ("hindsight_layout_check_synthetic", "hindsight", "127.0.0.1", 5432, str(data))
            cursor.fetchone.return_value = expected
            verify_target(cursor, expected[0])
            for index, wrong in enumerate(("hindsight", "other", "127.0.0.2", 5555, str(self.root))):
                cursor.fetchone.return_value = (*expected[:index], wrong, *expected[index + 1:])
                with self.assertRaises(ValueError):
                    verify_target(cursor, expected[0])

    def test_only_explicit_missing_roots(self):
        ids = {"coding-agent::demo", "coding-agent::gone", api.session_address(self.project)}
        mapping, retired = assignments(self.plan, ids)
        self.assertEqual(retired, {"coding-agent::gone"})
        self.assertEqual(mapping["coding-agent::demo"][1], "demo")
        with self.assertRaises(ValueError):
            assignments(self.plan, ids | {"other"})
        (self.root / "gone").symlink_to(self.root / "absent")
        with self.assertRaises(ValueError):
            assignments(self.plan, ids)

    def test_same_names_and_subdirectories(self):
        nested = self.root / "other" / "demo"
        nested.mkdir(parents=True)
        self.assertEqual(api.storage_root(nested, self.env), nested.parent)
        subprocess.run(["git", "init", "-q", str(nested)], check=True)
        self.assertEqual(api.storage_root(nested, self.env), nested)
        self.assertNotEqual(api.session_address(self.project), api.session_address(nested))
        self.assertEqual(api.storage_root(self.root, self.env), self.root)

    def test_scan_normalization(self):
        key = "project-scan-2026-12-27-demo"
        text = "Proje: demo — kök: /private\nAmaç: örnek\nTest/doğrulama: kontrol\nRiskler/tuzaklar: koşul"
        doc = normalize_scan(text, self.project, key)
        self.assertEqual(doc["document_id"], key)
        self.assertNotIn("/private", doc["content"])
        self.assertEqual([x.partition(":")[0] for x in doc["content"].splitlines()], ["Proje", *api.SCAN_SECTIONS])
        self.assertIn("koşul", doc["content"])
        self.assertIn("belirtilmemiş", doc["content"])
        for invalid in (text + "\nDiğer: bilinmiyor", text.replace("Proje: demo", "Proje: other")):
            with self.assertRaises(ValueError):
                normalize_scan(invalid, self.project, key)

    def test_transcript_index(self):
        def make(key):
            return historical(self.project, key, "private content", None, date(2026,12,1), ["Android test"])
        record = make("conversation:a")
        self.assertEqual(record, make("conversation:a"))
        self.assertNotEqual(record["document_id"], make("conversation:b")["document_id"])
        self.assertNotIn("private", record["content"])
        self.assertIn("Android", record["content"])
        self.assertIn("Test/kalite", record["content"])

    def test_retry_preserves_evidence(self):
        app = api.SessionMemoryApi(None, self.env)
        app.existing_scan = AsyncMock(return_value={"original_text": "test"})
        forward, duplicate = AsyncMock(), AsyncMock()
        asyncio.run(app.forward_scan("demo", {"content": "test", "document_id": "project-note-a"}, forward, duplicate))
        forward.assert_not_called()
        duplicate.assert_awaited_once()

    def test_authenticated_response_mapping_preserves_wrong_bank(self):
        async def run(name):
            send = AsyncMock()
            relay = api.compatible_response(send, "demo", "wire", "retain")
            await relay({"type": "http.response.start", "status": 200, "headers": []})
            await relay({"type": "http.response.body", "body": b'{"bank_id":', "more_body": True})
            await relay({"type": "http.response.body", "body": json.dumps(name).encode() + b'}'})
            return json.loads(send.await_args.args[0]["body"])["bank_id"]
        self.assertEqual(asyncio.run(run("demo")), "wire")
        self.assertEqual(asyncio.run(run("wrong")), "wrong")

    def test_panel_shows_native_alias(self):
        bank = {"bank_id": "coding-agent::demo", "display_alias": "demo"}
        api.label_panel_banks([bank], self.env)
        self.assertEqual(bank["name"], "demo")
        self.assertEqual(bank["bank_id"], "demo")

    def test_only_verified_project_address_can_be_mapped(self):
        sub = self.project / "docs"
        sub.mkdir()
        wire = api.session_address(sub)
        physical = "coding-agent::demo"
        item = {"content": "Test/kalite: Başarılı.", "context": "gate", "metadata": {"source": "session-agent"},
                "tags": ["session-agent"]}
        raw = json.dumps([wire, item["context"], item["content"]], ensure_ascii=False, separators=(",", ":"))
        item["document_id"] = "session-agent-" + digest(raw)
        writes = {}

        async def native(scope, receive, send):
            self.assertEqual(scope["path"], "/v1/default/banks/coding-agent::demo/memories")
            record, = json.loads((await receive())["body"])["items"]
            self.assertTrue(record["content"].startswith("Proje: demo "))
            self.assertNotIn(record["document_id"], writes)
            writes[record["document_id"]] = {"original_text": record["content"]}
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b'{"bank_id":"coding-agent::demo","success":true}'})

        self.enterContext(patch.dict("os.environ", {"HOME": str(self.root)}))
        server = api.SessionMemoryApi(native, self.env)
        server.resolve_address = AsyncMock(return_value=physical)

        async def lookup(bank, key):
            self.assertEqual(bank, physical)
            return writes.get(key)
        server.existing_scan = lookup

        async def request(address):
            responses = []

            async def send(msg):
                responses.append(msg)

            async def receive():
                payload = {"project_dir": str(sub), "items": [item], "async": False}
                return {"type": "http.request", "body": json.dumps(payload).encode()}
            await server({"type": "http", "method": "POST", "path": api.PREFIX+"banks/"+address+"/retain"},
                         receive, send)
            return responses

        self.assertEqual(asyncio.run(request(api.session_address(self.project)))[0]["status"], 404)
        server.resolve_address.assert_not_called()
        start, _ = asyncio.run(request(wire))
        self.assertNotEqual(start["status"], 200)
        self.assertFalse(writes)
        registry = self.root / ".local/state/coding-project-sync/registry.json"
        registry.parent.mkdir(parents=True)
        registry.write_text(json.dumps({
            "version": 1, "collection": str(self.root), "root_id": api.directory_id(self.root),
            "entries": {api.directory_id(self.project): {
                "phase": "live", "bank": physical, "path": str(self.project)}}}))
        for _ in range(2):
            start, body = asyncio.run(request(wire))
            self.assertEqual(start["status"], 200)
            self.assertEqual(json.loads(body["body"])["bank_id"], wire)
        server.resolve_address.assert_not_awaited()
        self.assertEqual(len(writes), 1)
