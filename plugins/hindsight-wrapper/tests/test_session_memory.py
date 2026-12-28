import asyncio
import importlib.util
import json
import hashlib
from pathlib import Path
import unittest
import tempfile
import os
from types import SimpleNamespace

MODULE = Path(__file__).resolve().parents[1] / "memory_api_session.py"
spec = importlib.util.spec_from_file_location("memory_api_session", MODULE)
wrapper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wrapper)


class SessionMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.project = self.root / "a" / "old"
        self.other = self.root / "b" / "old"
        self.project.mkdir(parents=True)
        self.other.mkdir(parents=True)
        self.env = {"HINDSIGHT_APPROVED_DIRS": str(self.root), "HINDSIGHT_LEGACY_PROJECTS": str(self.project)}
        self.bank = "session-agent::" + hashlib.sha256(str(self.project).encode()).hexdigest()

    def recall_body(self, project=None):
        return {"project_dir": str(project or self.project), "query": "fixture",
                "types": ["world", "experience", "observation"], "budget": "mid", "max_tokens": 2048}

    def retain_body(self):
        identity = json.dumps([self.bank, "fixture", "Synthetic summary"], separators=(",", ":")).encode()
        return {"project_dir": str(self.project), "items": [{"content": "Synthetic summary", "context": "fixture",
               "document_id": "session-agent-" + hashlib.sha256(identity).hexdigest(),
               "metadata": {"source": "session-agent"}, "tags": ["session-agent"]}], "async": False}

    def test_old_provider_and_all_overrides_removed(self):
        env = {
            "HINDSIGHT_API_LLM_PROVIDER": "openai-codex",
            "HINDSIGHT_API_LLM_1_PROVIDER": "openai-codex",
            "HINDSIGHT_API_LLM_STRATEGY": "{}",
            "HINDSIGHT_API_RETAIN_LLM_PROVIDER": "openai",
            "HINDSIGHT_API_REFLECT_LLM_1_PROVIDER": "openai",
            "HINDSIGHT_API_EMBEDDINGS_QUERY_PROVIDER": "remote",
            "HINDSIGHT_API_RERANKER_PROVIDER": "remote",
            "HINDSIGHT_API_RECALL_DECISION_MODEL_PROVIDER": "remote",
            "HINDSIGHT_API_WORKER_ENABLED": "true",
            "HINDSIGHT_API_EMBEDDINGS_ONNX_MODEL_ID": "fixture",
            "HINDSIGHT_API_DATABASE_URL": "pg0",
            "HINDSIGHT_API_HTTP_EXTENSION": "fixture",
        }
        wrapper.sanitize_environment(env)
        self.assertEqual({key: env[key] for key in wrapper.FIXED}, wrapper.FIXED)
        self.assertEqual(env["HINDSIGHT_API_DATABASE_URL"], "pg0")
        self.assertEqual(env["HINDSIGHT_API_EMBEDDINGS_ONNX_MODEL_ID"], "fixture")
        for key in [
            "HINDSIGHT_API_LLM_1_PROVIDER", "HINDSIGHT_API_LLM_STRATEGY",
            "HINDSIGHT_API_RETAIN_LLM_PROVIDER", "HINDSIGHT_API_REFLECT_LLM_1_PROVIDER",
            "HINDSIGHT_API_EMBEDDINGS_QUERY_PROVIDER", "HINDSIGHT_API_RECALL_DECISION_MODEL_PROVIDER",
            "HINDSIGHT_API_HTTP_EXTENSION",
        ]:
            self.assertNotIn(key, env)

    def test_remote_database_rejected(self):
        for url in ("postgresql://example.invalid/memory", "postgresql://localhost/memory?host=example.invalid"):
            with self.assertRaises(RuntimeError):
                wrapper.sanitize_environment({"HINDSIGHT_API_DATABASE_URL": url})

    def test_bank_overrides_cannot_enable_strategies_or_automatic_consolidation(self):
        config = SimpleNamespace(retain_extraction_mode="verbose", enable_observations=True,
                                 enable_auto_consolidation=True, retain_default_strategy="extract",
                                 retain_strategies={"extract": {}}, recall_decision_model_prune=True,
                                 recall_decision_model_dedup=True)
        result = wrapper.force_local_bank_config(config)
        self.assertEqual(result.retain_extraction_mode, "chunks")
        self.assertIsNone(result.retain_default_strategy)
        self.assertIsNone(result.retain_strategies)
        self.assertFalse(result.enable_observations)
        self.assertFalse(result.enable_auto_consolidation)
        self.assertFalse(result.recall_decision_model_prune)
        self.assertFalse(result.recall_decision_model_dedup)

    def request(self, path, method, body=None):
        forwarded = []
        responses = []

        async def app(scope, receive, send):
            forwarded.append(scope["path"])
            if scope["method"] == "POST":
                incoming = await receive()
                self.assertEqual(incoming["type"], "http.request")
                self.assertNotIn("project_dir", json.loads(incoming["body"]))
                self.assertEqual(dict(scope["headers"])[b"content-length"], str(len(incoming["body"])).encode())
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"{}"})

        async def receive():
            return {"type": "http.request", "body": json.dumps(body).encode(), "more_body": False}

        async def send(message):
            responses.append(message)

        asyncio.run(wrapper.SessionMemoryApi(app, self.env)(
            {"type": "http", "path": path, "method": method}, receive, send
        ))
        return forwarded, responses

    def test_only_verified_routes_are_forwarded(self):
        bank = self.bank
        for endpoint, method, upstream in [
            ("/session-memory/v1/status", "GET", "/health"),
            (f"/session-memory/v1/banks/{bank}/retain", "POST", f"/v1/default/banks/{bank}/memories"),
            (f"/session-memory/v1/banks/{bank}/recall", "POST", f"/v1/default/banks/{bank}/memories/recall"),
            ("/session-memory/v1/banks/coding-agent::old/recall", "POST", "/v1/default/banks/coding-agent::old/memories/recall"),
        ]:
            body = None
            if endpoint.endswith("/recall"):
                body = self.recall_body()
            elif endpoint.endswith("/retain"):
                body = self.retain_body()
            forwarded, responses = self.request(endpoint, method, body)
            self.assertEqual(forwarded, [upstream])
            self.assertIn(wrapper.POLICY_HEADER, responses[0]["headers"])
            if endpoint.endswith("/status"):
                self.assertIn((wrapper.POLICY_PID_HEADER, str(os.getpid()).encode()), responses[0]["headers"])
            else:
                self.assertNotIn(wrapper.POLICY_PID_HEADER, dict(responses[0]["headers"]))

    def test_retain_rejects_async_and_explicit_strategies_before_upstream(self):
        bank = self.bank
        body = self.retain_body()
        body["async"] = True
        forwarded, responses = self.request(f"/session-memory/v1/banks/{bank}/retain", "POST", body)
        self.assertEqual(forwarded, [])
        self.assertEqual(responses[0]["status"], 404)
        body["async"] = False
        body["items"][0]["strategy"] = "extract"
        forwarded, _ = self.request(f"/session-memory/v1/banks/{bank}/retain", "POST", body)
        self.assertEqual(forwarded, [])

    def test_direct_api_cannot_cross_project_scope_or_legacy_mappings(self):
        route = f"/session-memory/v1/banks/{self.bank}/recall"
        self.assertEqual(self.request(route, "POST", self.recall_body(self.other))[0], [])
        self.assertEqual(self.request(route, "POST", self.recall_body(Path("/")))[0], [])
        legacy = "/session-memory/v1/banks/coding-agent::old/recall"
        self.assertEqual(self.request(legacy, "POST", self.recall_body(self.other))[0], [])
        self.env["HINDSIGHT_LEGACY_PROJECTS"] += os.pathsep + str(self.other)
        self.assertEqual(self.request(legacy, "POST", self.recall_body())[0], [])

    def test_direct_api_rejects_reused_id_for_different_content_and_opt_out(self):
        path = f"/session-memory/v1/banks/{self.bank}/retain"
        body = self.retain_body()
        body["items"][0]["content"] = "Different content"
        self.assertEqual(self.request(path, "POST", body)[0], [])
        self.env["HINDSIGHT_NO_MEMORY"] = "1"
        self.assertEqual(self.request(path, "POST", self.retain_body())[0], [])

    def test_old_upstream_routes_cannot_override_or_retain(self):
        for endpoint in [
            "/session-memory/v1/banks/coding-agent::old/retain",
            "/v1/default/banks/old/memories",
            "/v1/default/banks/old/reflect",
            "/v1/default/banks/old/config",
            "/mcp",
        ]:
            forwarded, responses = self.request(endpoint, "POST")
            self.assertEqual(forwarded, [])
            self.assertEqual(responses[0]["status"], 404)
            self.assertNotIn(wrapper.POLICY_HEADER, responses[0]["headers"])


if __name__ == "__main__":
    unittest.main()
