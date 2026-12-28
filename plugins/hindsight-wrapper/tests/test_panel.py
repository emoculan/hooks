import asyncio
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / (name + ".py"))
    code = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(code)
    return code


api = module("memory_api_session")
desktop = module("open-hindsight-panel")
AUTH = b"Bearer " + b"1" * 64
BASE = "/v1/default/banks"


class PanelAccess(unittest.TestCase):
    def test_private_key_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp) / "key"
            self.assertIsNone(api.panel_credential(key))
            key.write_bytes(AUTH[7:])
            key.chmod(0o644)
            self.assertIsNone(api.panel_credential(key))
            key.chmod(0o600)
            self.assertEqual(api.panel_credential(key), AUTH)
            link = key.with_name("link")
            link.symlink_to(key)
            self.assertIsNone(api.panel_credential(link))
            key.write_bytes(b"")
            self.assertIsNone(api.panel_credential(key))

    def test_only_authenticated_management_reads(self):
        for bank in ("coding-agent::old", "session-agent::" + "f" * 64, "default"):
            for suffix in ("graph", "memories/list", "documents", "stats", "pages/tree"):
                scope = {"method": "GET", "path": f"{BASE}/{bank}/{suffix}"}
                self.assertFalse(api.panel_read_allowed(scope, AUTH))
                for key in (AUTH, b"Bearer wrong"):
                    scope["headers"] = [(b"authorization", key)]
                    self.assertEqual(api.panel_read_allowed(scope, AUTH), key == AUTH)
                    self.assertFalse(api.panel_read_allowed(scope, None))
                scope["headers"] = [(b"authorization", AUTH)] * 2
                self.assertFalse(api.panel_read_allowed(scope, AUTH))

    def test_no_management_writes_secrets_or_llm(self):
        for method in ("POST", "PATCH", "PUT", "DELETE", "GET"):
            paths = ["/mcp", "/metrics", "/v1/default/files/download/log"]
            paths += [f"{BASE}/demo/{suffix}" for suffix in (
                "health/llm", "memories/recall", "memories", "reflect", "config", "export",
                "audit-logs", "llm-requests", "webhooks", "documents/../config")]
            if method != "GET":
                paths += [BASE, BASE + "/demo/documents", BASE + "/demo/memories/list"]
            for path in paths:
                scope = {"method": method, "path": path, "headers": [(b"authorization", AUTH)]}
                self.assertFalse(api.panel_read_allowed(scope, AUTH), (method, path))

    def panel_trace_request(self, path, query=b"", method="GET", headers=None, credential=AUTH):
        messages = []

        async def native(*args):
            self.fail("Disabled LLM trace requests must never reach the native engine")

        async def receive():
            self.fail("Disabled LLM trace requests do not consume an incoming body")

        async def send(message):
            messages.append(message)

        asyncio.run(api.SessionMemoryApi(native, {}, credential)({
            "type": "http", "method": method, "path": path,
            "query_string": query,
            "headers": [(b"authorization", AUTH)] if headers is None else headers,
        }, receive, send))
        return messages

    def test_document_trace_card_gets_empty_paginated_response(self):
        bank = "session-agent::" + "f" * 64
        path = f"{BASE}/{bank}/llm-requests"
        fixtures = (
            (b"document_id=project-scan-example&group=true&limit=50", 50, 0),
            (b"document_id=note%20one", 50, 0),
            (b"operation_id=fixture-operation&group=true&limit=501&offset=17", 500, 17),
            (b"document_id=note&limit=1&offset=0", 1, 0),
        )
        for query, limit, offset in fixtures:
            with self.subTest(query=query):
                # The trace list remains outside the engine-forwarding panel allowlist.
                self.assertFalse(api.panel_read_allowed({
                    "method": "GET", "path": path, "headers": [(b"authorization", AUTH)],
                }, AUTH))
                result = self.panel_trace_request(path, query)
                self.assertEqual(result[0]["status"], 200)
                self.assertEqual(dict(result[0]["headers"])[b"content-type"], b"application/json")
                self.assertEqual(dict(result[0]["headers"])[b"cache-control"], b"no-store")
                self.assertEqual(json.loads(result[1]["body"]), {
                    "bank_id": bank, "total": 0, "limit": limit, "offset": offset,
                    "items": [], "retention_days": None,
                })

    def test_empty_document_trace_list_requires_single_valid_panel_credential(self):
        path = f"{BASE}/example/llm-requests"
        query = b"document_id=note&group=true&limit=50"
        for headers, credential in (
            ([], AUTH),
            ([(b"authorization", b"Bearer wrong")], AUTH),
            ([(b"authorization", AUTH), (b"Authorization", AUTH)], AUTH),
            ([(b"authorization", AUTH)], None),
        ):
            with self.subTest(headers=headers, credential=credential):
                self.assertEqual(self.panel_trace_request(path, query, headers=headers,
                                                         credential=credential)[0]["status"], 404)

    def test_disabled_trace_boundaries_stay_closed(self):
        path = f"{BASE}/example/llm-requests"
        for method in ("POST", "PATCH", "PUT", "DELETE", "HEAD"):
            with self.subTest(method=method):
                self.assertEqual(self.panel_trace_request(path, b"document_id=note", method)[0]["status"], 404)
        for invalid in (
            f"{path}/stats", f"{path}/request-id", f"{path}/", f"{BASE}/../llm-requests",
            f"{BASE}/./llm-requests", f"{BASE}/bad\\bank/llm-requests", f"{BASE}//llm-requests",
            f"{BASE}/example/audit-logs",
        ):
            with self.subTest(path=invalid):
                self.assertEqual(self.panel_trace_request(invalid, b"document_id=note")[0]["status"], 404)
        for query in (
            b"", b"trace_id=trace", b"document_id=", b"document_id=a&document_id=b",
            b"document_id=note&provider=secret-provider", b"document_id=note&limit=0",
            b"document_id=note&limit=invalid", b"document_id=note&limit=1&limit=2",
            b"document_id=note&offset=-1", b"document_id=%ff",
        ):
            with self.subTest(query=query):
                self.assertEqual(self.panel_trace_request(path, query)[0]["status"], 404)

    def test_all_banks_paginated_and_credential_stripped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "demo").mkdir()
            key = "session-agent::" + hashlib.sha256(str(root / "demo").encode()).hexdigest()
            ids = ["coding-agent::demo", key, "session-agent::" + "f" * 64, "default"]
            original = {"banks": [{"bank_id": x, "name": x} for x in ids], "total": 7}
            sent = []

            async def native(scope, receive, send):
                self.assertEqual(scope["query_string"], b"offset=3&limit=4")
                self.assertEqual(scope["headers"], [])
                await send({"type": "http.response.start", "status": 200, "headers": []})
                raw = json.dumps(original).encode()
                for blob, more in [(raw[:6], True), (raw[6:], False)]:
                    await send({"type": "http.response.body", "body": blob, "more_body": more})

            async def output(message):
                sent.append(message)

            wrapper = api.SessionMemoryApi(native, {"HINDSIGHT_APPROVED_DIRS": str(root)}, AUTH)
            asyncio.run(wrapper({"type": "http", "method": "GET", "path": BASE,
                                 "query_string": b"offset=3&limit=4",
                                 "headers": [(b"authorization", AUTH), (b"cookie", b"unused")]}, None, output))
            data = json.loads(sent[1]["body"])
            self.assertEqual(data["total"], 7)
            self.assertEqual([x["bank_id"] for x in data["banks"]], ids)
            self.assertEqual(data["banks"][1]["name"], "demo · Oturum")
            self.assertEqual(data["banks"][2]["name"], ids[2])
            self.assertEqual(int(dict(sent[0]["headers"])[b"content-length"]), len(sent[1]["body"]))

    def test_archive_filter_precedes_pagination(self):
        from urllib.parse import parse_qs
        items = [{"bank_id": name} for name in ("old", "one", "two", "three")]
        sent = []

        async def native(scope, receive, send):
            query = parse_qs(scope["query_string"].decode())
            offset = int(query["offset"][0])
            limit = int(query["limit"][0])
            data = dict(total=len(items), banks=items[offset:offset + limit], offset=offset, limit=limit)
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": json.dumps(data).encode()})

        async def send(message):
            sent.append(message)

        registry = {"id": {"bank": "old", "phase": "archived"}}
        with patch.object(api, "project_registry", return_value=registry):
            asyncio.run(api.panel_bank_list(native, {"query_string": b"offset=0&limit=2"}, None, send, {}))
        data = json.loads(sent[1]["body"])
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["banks"], items[1:3])

    def test_unverified_browser_cannot_list_banks(self):
        response = []

        async def output(message):
            response.append(message)

        asyncio.run(api.SessionMemoryApi(None, {}, AUTH)(
            {"type": "http", "method": "GET", "path": BASE}, None, output))
        self.assertEqual(response[0]["status"], 404)


class LoginTests(unittest.TestCase):
    def test_only_desktop_opens_browser(self):
        with patch.object(desktop, "ready", return_value=True), patch.object(desktop.subprocess, "run") as status, \
                patch.object(desktop.subprocess, "call", return_value=0) as launch:
            status.return_value.returncode = 0
            self.assertEqual(desktop.main(["--wait-ready"]), 0)
            launch.assert_not_called()
            self.assertEqual(desktop.main(["--open"]), 0)
            launch.assert_called_once_with(["/usr/bin/xdg-open", "http://127.0.0.1:9999/dashboard"])

    def test_failed_start_never_opens_browser(self):
        with patch.object(desktop.time, "monotonic", side_effect=[0, 1, 181]), \
                patch.object(desktop.time, "sleep"), patch.object(desktop.subprocess, "run") as status, \
                patch.object(desktop.subprocess, "call") as launch:
            status.return_value.returncode = 1
            self.assertEqual(desktop.main(["--open"]), 1)
            launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
