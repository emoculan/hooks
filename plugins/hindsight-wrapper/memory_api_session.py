"""Local-only Hindsight entry point for explicit session-agent memory."""

from __future__ import annotations

import asyncio
from datetime import date
import os
import json
import hashlib
import hmac
import re
import stat
import sys
import unicodedata
from pathlib import Path
import subprocess
from urllib.parse import parse_qs, urlencode, urlparse

POLICY_HEADER = (b"x-hindsight-session-memory", b"no-llm-v1")
POLICY_PID_HEADER = b"x-hindsight-session-pid"
PREFIX = "/session-memory/v1/"
ROUTE = re.compile(r"banks/(session-agent::[0-9a-f]{64}|coding-agent::[^/]+)/(?P<operation>retain|recall)")

# Separate from the project-scoped MCP. The dashboard has no write, model,
# configuration, export, webhook, log or file-download capability.
PANEL_GET = re.compile(
    r"/(?:v1/)?version|/v1/default/(?:chunks/.+|banks(?:/[^/]+/(?:"
    r"graph|stats(?:/summary|/memories-timeseries)?|tags|aliases|"
    r"memories/(?:list|[0-9a-fA-F-]{36}(?:/history)?)|"
    r"entities(?:/[^/]+)?|observations/(?:tree|scopes)|"
    r"documents(?:/.+)?|operations(?:/[^/]+)?|directives(?:/[^/]+)?|"
    r"mental-models(?:/[0-9a-fA-F-]{36}(?:/history)?)?|"
    r"pages/(?:tree|[0-9a-fA-F-]{36})))?)"
)


def panel_credential(path):
    """No key or unsafe permissions disable just the optional dashboard."""
    try:
        with open(path, "rb", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
            meta = os.fstat(stream.fileno())
            if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
                return None
            key = stream.read(66).strip()
            if re.fullmatch(rb"[0-9a-f]{64}", key) and meta.st_size <= 65:
                return b"Bearer " + key
    except OSError:
        pass
    return None


def panel_read_allowed(scope, credential):
    path = scope["path"]
    if not credential or scope["method"] != "GET" or not PANEL_GET.fullmatch(path):
        return False
    if any(part in (".", "..", "") for part in path[1:].split("/")) or "\\" in path:
        return False
    return panel_authorized(scope, credential)


def panel_authorized(scope, credential):
    auth = [v for k, v in scope.get("headers", []) if k.lower() == b"authorization"]
    return len(auth) == 1 and hmac.compare_digest(auth[0], credential)


async def panel_empty_llm_requests(scope, credential, send):
    """Answer the detail card locally. The engine's private trace API stays closed."""
    match = re.fullmatch(r"/v1/default/banks/([^/]+)/llm-requests", scope["path"])
    if not credential or scope["method"] != "GET" or not match or not panel_authorized(scope, credential):
        return False
    bank = match.group(1)
    if bank in (".", "..") or "\\" in bank:
        return False
    try:
        query = parse_qs(scope.get("query_string", b"").decode("ascii"), keep_blank_values=True,
                         max_num_fields=16, errors="strict")
        if query.keys() - {"document_id", "operation_id", "group", "limit", "offset"}:
            return False
        if any(len(v) != 1 or not v[0] for v in query.values()) or not ({"document_id", "operation_id"} & query.keys()):
            return False
        limit, offset = int(query.get("limit", ["50"])[0]), int(query.get("offset", ["0"])[0])
        if limit < 1 or offset < 0:
            return False
    except ValueError:
        return False
    body = json.dumps({"bank_id": bank, "total": 0, "limit": min(limit, 500), "offset": offset,
                       "items": [], "retention_days": None}).encode()
    await send({"type": "http.response.start", "status": 200, "headers": [
        (b"content-type", b"application/json"), (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": body})
    return True


def directory_id(path):
    """Linux inode and full birth time survive a rename, unlike the path or ctime."""
    result = subprocess.check_output(
        ["/usr/bin/stat", "-c", "%i:%.9W", "--", str(path)], env={"LC_ALL": "C"},
        text=True, stderr=subprocess.DEVNULL, timeout=3).strip()
    if not re.fullmatch(r"[1-9]\d*:[1-9]\d*\.\d{9}", result):
        raise ValueError("No reliable directory identity")
    return result


def project_registry(env):
    base = env.get("HINDSIGHT_PROJECT_COLLECTION")
    if not base:
        return None
    path = Path.home() / ".local/state/coding-project-sync/registry.json"
    if not path.is_file() or path.is_symlink():
        raise ValueError("Managed project registry unavailable")
    data = json.loads(path.read_text())
    if (not isinstance(data, dict) or data.get("collection") != base or data.get("version") != 1
            or not isinstance(data.get("entries"), dict) or data.get("root_id") != directory_id(base)):
        raise ValueError("Collection identity changed")
    return data["entries"]


def managed_bank(project, env):
    base = Path(env["HINDSIGHT_PROJECT_COLLECTION"])
    if project == base or not project.is_relative_to(base):
        return None
    entries = project_registry(env)
    entry = entries.get(directory_id(project))
    if not isinstance(entry, dict) or entry.get("path") != str(project) or entry.get("phase") != "live":
        raise ValueError("Project registration pending")
    bank = entry["bank"]
    if not re.fullmatch(r"session-agent::[a-f0-9]{64}|coding-agent::[\w.-]+", bank):
        raise ValueError("Invalid physical bank")
    return bank


def label_panel_banks(banks, env):
    """The primary alias is a working Hindsight address, also used by the dashboard."""
    for bank in banks:
        if bank.get("display_alias"):
            bank["bank_id"] = bank["display_alias"]
            bank["name"] = bank["display_alias"]
    missing = {
        b["bank_id"]: b for b in banks
        if b["bank_id"].startswith("session-agent::") and b.get("name") in (None, "", b["bank_id"])
    }
    if not missing:
        return
    for entry in configured_approved_dirs(env):
        try:
            root = Path(entry).expanduser().resolve(strict=True)
            if not root.is_dir():
                continue
            for candidate in (root, *root.iterdir()):
                if candidate.is_symlink() or not candidate.is_dir():
                    continue
                key = "session-agent::" + hashlib.sha256(os.fsencode(candidate)).hexdigest()
                if key in missing:
                    missing.pop(key)["name"] = (candidate.name if env.get("HINDSIGHT_PROJECT_COLLECTION")
                                                else f"{candidate.name} · Oturum")
                if not missing:
                    return
        except OSError:
            continue


async def panel_bank_list(app, scope, receive, send, env):
    """Only the bank index needs presentation labels. Stream all other reads as-is."""
    start = None
    body = bytearray()
    try:
        entries = project_registry(env) or {}
        hidden = {e["bank"] for e in entries.values() if e.get("bank") and e["phase"] != "live"}
    except (ValueError, TypeError, KeyError, AttributeError, OSError, subprocess.SubprocessError):
        await send({"type": "http.response.start", "status": 503,
                    "headers": [(b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": b""})
        return
    page = None

    async def display(message):
        nonlocal start, page
        if message["type"] == "http.response.start" and message["status"] == 200:
            start = message
        elif start is not None and message["type"] == "http.response.body":
            body.extend(message["body"])
            if message.get("more_body", False):
                return
            data = json.loads(body)
            if hidden:
                page = data
                return
            label_panel_banks(data["banks"], env)
            output = json.dumps(data, ensure_ascii=False).encode()
            headers = [(k, v) for k, v in start["headers"] if k.lower() not in (b"content-length", b"etag")]
            headers.append((b"content-length", str(len(output)).encode()))
            await send({**start, "headers": headers})
            await send({**message, "body": output})
        else:
            await send(message)

    await app(scope, receive, display)
    if page is None:
        return
    # Apply pagination after filtering, including searches in which only a
    # subset of archived banks appear. Keep the original request validation.
    offset, limit = page.get("offset", 0), page.get("limit", len(page["banks"]))
    query = parse_qs(scope.get("query_string", b"").decode(), keep_blank_values=True)
    first = page
    visible = []
    cursor = 0
    while cursor < first["total"]:
        if cursor != offset:
            query.update(offset=[str(cursor)], limit=["100"])
            body.clear()
            start = page = None
            await app({**scope, "query_string": urlencode(query, doseq=True).encode()}, receive, display)
            if page is None:
                return
        else:
            page = first
        if not page["banks"]:
            break
        visible.extend(b for b in page["banks"] if b["bank_id"] not in hidden)
        cursor += len(page["banks"])
    first.update(banks=visible[offset:offset + limit], total=len(visible))
    hidden.clear()
    body.clear()
    await display({"type": "http.response.body", "body": json.dumps(first).encode()})

# Preserve the existing local data source and cached ONNX model settings. Any
# old provider, per-operation override, failover member, worker or extension
# setting is discarded before Hindsight is imported.
PRESERVED = {
    "HINDSIGHT_API_DATABASE_URL",
    "HINDSIGHT_API_READ_DATABASE_URL",
    "HINDSIGHT_API_MIGRATION_DATABASE_URL",
    "HINDSIGHT_API_DATABASE_SCHEMA",
    "HINDSIGHT_API_DATABASE_BACKEND",
    "HINDSIGHT_API_VECTOR_EXTENSION",
    "HINDSIGHT_API_TEXT_SEARCH_EXTENSION",
    "HINDSIGHT_API_HOST",
    "HINDSIGHT_API_PORT",
    "HINDSIGHT_API_RUN_MIGRATIONS_ON_STARTUP",
}
PRESERVED_PREFIXES = (
    "HINDSIGHT_API_EMBEDDINGS_ONNX_",
    "HINDSIGHT_API_RERANKER_ONNX_",
)
FIXED = {
    "HINDSIGHT_API_LLM_PROVIDER": "none",
    "HINDSIGHT_API_RETAIN_EXTRACTION_MODE": "chunks",
    "HINDSIGHT_API_ENABLE_OBSERVATIONS": "false",
    "HINDSIGHT_API_ENABLE_AUTO_CONSOLIDATION": "false",
    "HINDSIGHT_API_EMBEDDINGS_PROVIDER": "onnx",
    "HINDSIGHT_API_RERANKER_PROVIDER": "onnx",
    "HINDSIGHT_API_DECISION_MODEL_PROVIDER": "none",
    "HINDSIGHT_API_SKIP_LLM_VERIFICATION": "true",
    "HINDSIGHT_API_MCP_ENABLED": "false",
    "HINDSIGHT_API_WORKER_ENABLED": "false",
    "HINDSIGHT_API_RETAIN_BATCH_ENABLED": "false",
    "HINDSIGHT_API_ENABLE_BANK_CONFIG_API": "false",
    "HINDSIGHT_API_ENABLE_BANK_LLM_HEALTH": "false",
    "HINDSIGHT_API_ENABLE_FILE_UPLOAD_API": "false",
    "HINDSIGHT_API_ENABLE_DOCUMENT_EXPORT_API": "false",
    "HINDSIGHT_API_ENABLE_DOCUMENT_IMPORT_API": "false",
    "HINDSIGHT_API_HOST": "127.0.0.1",
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
}


def sanitize_environment(env):
    for key in list(env):
        if key.startswith("HINDSIGHT_API_") and key not in PRESERVED and not key.startswith(PRESERVED_PREFIXES):
            del env[key]
    env.update(FIXED)

    for key in ("HINDSIGHT_API_DATABASE_URL", "HINDSIGHT_API_READ_DATABASE_URL", "HINDSIGHT_API_MIGRATION_DATABASE_URL"):
        value = env.get(key)
        if not value or value == "pg0" or value.startswith("pg0://"):
            continue
        url = urlparse(value)
        if url.scheme not in ("postgres", "postgresql") or url.hostname not in ("127.0.0.1", "::1", "localhost") or url.query:
            raise RuntimeError("Hindsight session memory requires a local database")


def require_safe_config(config):
    """Check the effective process configuration before constructing the engine."""
    if (
        config.llm_provider != "none"
        or config.retain_extraction_mode != "chunks"
        or config.enable_observations
        or config.enable_auto_consolidation
        or config.worker_enabled
        or config.retain_batch_enabled
        or config.mcp_enabled
        or config.embeddings_provider != "onnx"
        or config.reranker_provider != "onnx"
        or config.query_embeddings is not None
        or config.passage_embeddings is not None
        or config.vlm_provider not in (None, "none")
        or any(getattr(config, f"{operation}_llm_provider") not in (None, "none")
               for operation in ("retain", "reflect", "consolidation", "mental_model_refresh"))
        or any(getattr(config, f"{prefix}llm_members") or getattr(config, f"{prefix}llm_strategy")
               for prefix in ("", "retain_", "reflect_", "consolidation_", "mental_model_refresh_"))
        or any(config.decision_model_config(operation) is not None
               for operation in ("recall", "reflect", "consolidation"))
    ):
        raise RuntimeError("Hindsight effective no-LLM configuration could not be verified")


def force_local_bank_config(config):
    """Ignore old bank behavior overrides in memory, without changing stored settings."""
    config.retain_extraction_mode = "chunks"
    config.retain_default_strategy = None
    config.retain_strategies = None
    config.enable_observations = False
    config.enable_auto_consolidation = False
    config.recall_decision_model_prune = False
    config.recall_decision_model_dedup = False
    return config


def configured_approved_dirs(env):
    raw = env.get("HINDSIGHT_APPROVED_DIRS")
    if raw:
        return raw.split(os.pathsep)
    try:
        config = json.loads((Path.home() / ".hindsight/coding-agent.json").read_text())
        roots = config.get("optInPaths")
        if config.get("optInOnly") and isinstance(roots, list):
            return [root for root in roots if isinstance(root, str)]
        return []
    except FileNotFoundError:
        return [str(Path.home() / "projects")]
    except (OSError, ValueError, TypeError, AttributeError):
        return []


def canonical_project(directory, env):
    if not isinstance(directory, str) or not Path(directory).is_absolute():
        return None
    try:
        root = Path(directory).resolve(strict=True)
        if not root.is_dir():
            return None
        git = subprocess.run(["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                             timeout=1.2, capture_output=True, text=True, check=False)
        if git.returncode == 0:
            common = Path(git.stdout.strip()).resolve(strict=True)
            root = common.parent if common.name == ".git" else common
        elif git.returncode != 128:
            return None
        for configured in configured_approved_dirs(env):
            try:
                approved = Path(configured).expanduser().resolve(strict=True)
            except OSError:
                continue
            if approved.is_dir() and root.is_relative_to(approved):
                return root
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def authorized_project(bank, operation, directory, env):
    if env.get("HINDSIGHT_NO_MEMORY", "").lower() in ("1", "true"):
        return None
    project = canonical_project(directory, env)
    if project is None:
        return None
    if bank.startswith("session-agent::"):
        expected = "session-agent::" + hashlib.sha256(str(project).encode()).hexdigest()
        return project if bank == expected else None
    if operation != "recall" or bank != "coding-agent::" + project.name:
        return None
    candidates = {
        candidate for value in env.get("HINDSIGHT_LEGACY_PROJECTS", "").split(os.pathsep) if value
        if (candidate := canonical_project(str(Path(value).expanduser().absolute()), env)) is not None
        and candidate.name == project.name
    }
    return project if candidates == {project} else None


def session_address(project):
    return "session-agent::" + hashlib.sha256(os.fsencode(project)).hexdigest()


def storage_root(project, env):
    """Collapse non-Git subfolders only in an explicitly configured project collection."""
    base = env.get("HINDSIGHT_PROJECT_COLLECTION")
    if not base:
        return project
    root = Path(base).expanduser().resolve(strict=True)
    if not project.is_relative_to(root) or root == project:
        return project
    # canonical_project has already resolved linked Git worktrees. A nested
    # repository remains independent, including when its basename is reused.
    if (project / ".git").exists() or project.name.endswith(".git"):
        return project
    candidate = root / project.relative_to(root).parts[0]
    if canonical_project(str(candidate), env) != candidate:
        raise ValueError("Unverified project root")
    return candidate


def valid_memory_request(bank, operation, payload):
    """Accept the same limited payload as the CLI/MCP adapter."""
    if not isinstance(payload, dict):
        return False
    if operation == "recall":
        query = payload.get("query")
        return (
            set(payload) == {"query", "types", "budget", "max_tokens"}
            and isinstance(query, str) and 0 < len(query.strip()) <= 4000
            and payload["types"] == ["world", "experience", "observation"]
            and payload["budget"] == "mid" and payload["max_tokens"] == 2048
        )
    items = payload.get("items")
    if set(payload) != {"items", "async"} or payload["async"] is not False or not isinstance(items, list) or len(items) != 1:
        return False
    item = items[0]
    if not isinstance(item, dict) or set(item) != {"content", "context", "document_id", "metadata", "tags"}:
        return False
    content, context = item["content"], item["context"]
    if not isinstance(content, str) or not isinstance(context, str) or not (0 < len(content.strip()) <= 12000 and 0 < len(context.strip()) <= 120):
        return False
    try:
        identity = json.dumps([bank, context, content], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except UnicodeError:
        return False
    expected_id = "session-agent-" + hashlib.sha256(identity).hexdigest()
    return (
        item["document_id"] == expected_id
        and item["metadata"] == {"source": "session-agent"}
        and item["tags"] == ["session-agent"]
    )


SCAN_SECTIONS = (
    "Amaç", "Mimari", "Giriş noktaları", "Çalıştırma", "Test/kalite",
    "Önemli kararlar", "Açık işler/riskler", "Tuzaklar",
)


def record_slug(value):
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", value)
    ascii_name = unicodedata.normalize("NFKD", value.lower().replace("ı", "i")).encode("ascii", "ignore").decode()
    return re.sub("[^a-z0-9]+", "-", ascii_name).strip("-")[:80].rstrip("-") or "proje"


def format_record(item, project):
    """Render only supplied facts. The verified root supplies the project line."""
    project_name = " ".join(project.name.split())
    slug = record_slug(project_name)
    key = item["context"].strip()
    scan = key == "project-scan" or key.startswith("project-scan-")
    if len(key.splitlines()) != 1:
        raise ValueError("Konu anahtarı tek satır olmalı.")
    lines = [s.strip() for s in item["content"].splitlines() if s.strip()]
    if lines and lines[0].startswith("Proje:"):
        supplied = lines.pop(0).split(":", 1)[1].split(" — ", 1)[0].strip()
        if record_slug(supplied) != slug:
            raise ValueError("Proje adı etkin proje köküyle uyuşmuyor.")
    if not lines or any(s.startswith("Proje:") for s in lines):
        raise ValueError("Kayıt tek bir proje için doğrulanmış bilgi içermeli.")

    fields = {}
    has_section = any(s.partition(":")[0].strip() in SCAN_SECTIONS for s in lines)
    for line in lines:
        label, _, value = line.partition(":")
        label, value = label.strip(), value.strip()
        if label not in SCAN_SECTIONS:
            if not scan and not has_section:
                # Older clients still send a single free-form summary.
                fields["Bulgu"] = " ".join(lines)
                break
            raise ValueError("Her bölüm ayrı satırda olmalı. Beklenen sıra: " + ", ".join(SCAN_SECTIONS))
        if not value or value in {"-", "…", "..."} or label in fields:
            raise ValueError(f"{label} bölümü bir kez yazılmalı ve boş bırakılmamalı.")
        fields[label] = value
    if scan:
        missing = [name for name in SCAN_SECTIONS if name not in fields]
        if missing:
            raise ValueError("Eksik bölümler: " + ", ".join(missing))
        if key == "project-scan":
            key = f"project-scan-{date.today().isoformat()}-{slug}"
        else:
            match = re.fullmatch(r"project-scan-([0-9]{4}-[0-9]{2}-[0-9]{2})-([a-z0-9-]+)", key)
            if not match or match[2] != slug:
                raise ValueError("Tam tarama için project-scan anahtarını kullanın.")
            try:
                date.fromisoformat(match[1])
            except ValueError:
                raise ValueError("Tarama tarihi geçersiz.") from None

    body = [f"Proje: {project_name} — kök: ."]
    if not scan:
        body.append(f"Konu: {key}")
    body.extend(f"{label}: {fields[label]}" for label in (*SCAN_SECTIONS, "Bulgu") if label in fields)
    content = "\n".join(body)
    if len(content) > 12000:
        raise ValueError("Başlıklarla birlikte en fazla 12000 karakter yazın.")
    suffix = hashlib.sha256(content.encode()).hexdigest()[:20]
    doc_id = key if scan else f"project-note-{slug}-{record_slug(key)}-{suffix}"
    return {**item, "content": content, "document_id": doc_id, "context": key}


async def read_payload(receive):
    body = bytearray()
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return None
        body.extend(message.get("body", b""))
        if len(body) > 100_000:
            return None
        if not message.get("more_body", False):
            return bytes(body)


def compatible_response(send, physical, address, operation):
    """Keep strict acknowledgement checks working in already running MCP clients."""
    start = None
    body = bytearray()

    async def relay(message):
        nonlocal start
        if message["type"] == "http.response.start":
            if (operation == "retain" and message["status"] == 200) or message["status"] == 404:
                start = message
                return
        elif start is not None and message["type"] == "http.response.body":
            body.extend(message["body"])
            if message.get("more_body", False):
                return
            output = bytes(body)
            try:
                data = json.loads(output)
            except ValueError:
                data = None
            if isinstance(data, dict):
                if data.get("bank_id") == physical:
                    data["bank_id"] = address
                if data.get("detail") == f"Bank '{physical}' not found":
                    data["detail"] = f"Bank '{address}' not found"
                output = json.dumps(data).encode()
            headers = [(k, v) for k, v in start["headers"] if k.lower() not in (b"content-length", b"etag")]
            headers.append((b"content-length", str(len(output)).encode()))
            await send({**start, "headers": headers})
            message = {**message, "body": output}
        await send(message)
    return relay


class SessionMemoryApi:
    """Scoped recall/retain for agents and separate, authenticated panel reads."""

    def __init__(self, app, env=None, panel_auth=None):
        self.app = app
        self.env = os.environ if env is None else env
        self.panel_auth = panel_auth
        # The local launcher runs a single process. Keep the name check and
        # synchronous scan write together, even for parallel session agents.
        self.scan_lock = asyncio.Lock()

    async def existing_scan(self, bank, document_id):
        from hindsight_api.models import RequestContext
        return await self.app.state.memory.get_document(document_id, bank, request_context=RequestContext())

    async def resolve_address(self, address):
        from hindsight_api.models import RequestContext
        return await self.app.state.memory.resolve_bank_alias(address, request_context=RequestContext())

    async def forward_scan(self, bank, item, forward, duplicate=None):
        async with self.scan_lock:
            original = await self.existing_scan(bank, item["document_id"])
            if original is not None and original.get("original_text") != item["content"]:
                digest = hashlib.sha256(item["content"].encode()).hexdigest()
                item["document_id"] += "-" + digest[:20]
                revision = await self.existing_scan(bank, item["document_id"])
                if revision is not None and revision.get("original_text") != item["content"]:
                    raise RuntimeError("Conflicting scan revision")
                original = revision
            # The native delta writer would re-chunk normalized historical
            # documents and replace source evidence even on an identical retry.
            if original is not None and duplicate is not None:
                return await duplicate()
            return await forward()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope["path"]
        method = scope["method"]
        if await panel_empty_llm_requests(scope, self.panel_auth, send):
            return
        if panel_read_allowed(scope, self.panel_auth):
            # Never pass the dashboard credential, tenant overrides or cookies
            # to the underlying engine. Keep pagination and filters intact.
            headers = [(k, v) for k, v in scope.get("headers", []) if k.lower() in (b"host", b"accept")]
            panel_scope = {**scope, "headers": headers}
            if path == "/v1/default/banks":
                await panel_bank_list(self.app, panel_scope, receive, send, self.env)
            else:
                await self.app(panel_scope, receive, send)
            return
        if method == "GET" and path in ("/health", "/health/live", "/health/ready"):
            await self.app(scope, receive, send)
            return

        match = ROUTE.fullmatch(path.removeprefix(PREFIX)) if path.startswith(PREFIX) else None
        if method == "GET" and path == PREFIX + "status":
            upstream = "/health"
        elif method == "POST" and match:
            bank, operation = match.groups()
            if bank.startswith("coding-agent::") and operation != "recall":
                await self.reject(send)
                return
            raw_body = await read_payload(receive)
            try:
                payload = json.loads(raw_body) if raw_body is not None else None
            except (ValueError, UnicodeError):
                payload = None
            directory = payload.pop("project_dir", None) if isinstance(payload, dict) else None
            project = authorized_project(bank, operation, directory, self.env)
            if project is None or not valid_memory_request(bank, operation, payload):
                await self.reject(send)
                return
            # Verify the original, project-bound wire identifier BEFORE mapping
            # it. The engine resolves aliases for HTTP, but direct scan lookups
            # need the same physical id, too.
            wire_bank = bank
            if self.env.get("HINDSIGHT_PROJECT_COLLECTION"):
                try:
                    project = storage_root(project, self.env)
                    physical = managed_bank(project, self.env)
                except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                    return await self.reject(send)
                if bank.startswith("session-agent::"):
                    bank = physical or await self.resolve_address(session_address(project))
                elif physical is not None and bank != physical:
                    return await self.reject(send)
            upstream = f"/v1/default/banks/{bank}/memories"
            if operation == "recall":
                upstream += "/recall"
            else:
                try:
                    item = format_record(payload["items"][0], project)
                except ValueError as error:
                    await send({"type": "http.response.start", "status": 422, "headers": [
                        POLICY_HEADER, (b"x-hindsight-record-error", b"format"), (b"content-type", b"application/json")
                    ]})
                    await send({"type": "http.response.body", "body": json.dumps({"detail": str(error)}).encode()})
                    return
                payload["items"] = [item]
        else:
            await self.reject(send)
            return

        async def forward():
            if method == "GET":
                return await self.app({**scope, "path": upstream, "raw_path": upstream.encode(), "query_string": b""},
                                      receive, verified_send)
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            sent = False

            async def replay():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            headers = [(k, v) for k, v in scope.get("headers", []) if k.lower() != b"content-length"]
            headers.append((b"content-length", str(len(body)).encode()))
            response = verified_send
            if wire_bank != bank:
                response = compatible_response(verified_send, bank, wire_bank, operation)
            await self.app({**scope, "path": upstream, "raw_path": upstream.encode(), "query_string": b"",
                            "headers": headers}, replay, response)

        async def verified_send(message):
            if message["type"] == "http.response.start":
                headers = [*message.get("headers", []), POLICY_HEADER]
                if method == "GET" and path == PREFIX + "status":
                    headers.append((POLICY_PID_HEADER, str(os.getpid()).encode()))
                if method == "POST" and operation == "retain":
                    headers.append((b"x-hindsight-document-id", item["document_id"].encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        async def duplicate():
            body = json.dumps({"success": True, "bank_id": wire_bank, "async": False, "items_count": 1}).encode()
            await verified_send({"type": "http.response.start", "status": 200,
                                 "headers": [(b"content-type", b"application/json")]})
            await verified_send({"type": "http.response.body", "body": body})

        if method == "POST" and operation == "retain" and (
                self.env.get("HINDSIGHT_PROJECT_COLLECTION") or item["document_id"].startswith("project-scan-")):
            return await self.forward_scan(bank, item, forward, duplicate)
        return await forward()

    @staticmethod
    async def reject(send):
        await send({"type": "http.response.start", "status": 404, "headers": []})
        await send({"type": "http.response.body", "body": b"Unavailable"})


def main():
    sanitize_environment(os.environ)

    from hindsight_api import config
    from hindsight_api.config_resolver import ConfigResolver
    from hindsight_api import main as server_main

    # Hindsight's entry point normally re-loads .env with override=True. The
    # launcher has already read the chosen config and applied the local policy.
    server_main.load_dotenv_for_entrypoint = lambda: None
    config.clear_config_cache()
    require_safe_config(config._get_raw_config())
    if sys.argv[1:] == ["--check-config"]:
        print("Hindsight effective no-LLM configuration verified")
        return 0
    sys.argv[:] = [sys.argv[0], "--host", "127.0.0.1", "--port", os.environ.get("HINDSIGHT_API_PORT", "8888"), "--workers", "1"]

    resolve = ConfigResolver._with_overrides

    def guarded_config(self, overrides):
        return force_local_bank_config(resolve(self, overrides))

    ConfigResolver._with_overrides = guarded_config
    create_app = server_main.create_app

    def guarded_app(*args, **kwargs):
        auth = panel_credential(Path.home() / ".config/hindsight/control-plane.key")
        return SessionMemoryApi(create_app(*args, **kwargs), panel_auth=auth)

    server_main.create_app = guarded_app
    return server_main.main()


if __name__ == "__main__":
    raise SystemExit(main())
