"""Eski kuyruk durumunu gözlemlemek için uyumluluk araçları."""

from __future__ import annotations

import json
import os
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .config import Config, load_config
from .policy import is_one_off_approval, is_temporary
from .provider import (
    ACCESS_FORBIDDEN_CODES,
    FORBIDDEN_ERROR_CODES,
    QUOTA_ERROR_CODES,
    QUOTA_MESSAGE_MARKERS,
    Completion,
    Provider,
    ProviderError,
)
from .schemas import SchemaError, validate_output
from .store import Store, utc_now
from .vault import vault_target

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PROMPT_PATH = PROJECT_ROOT / "prompts" / "learn_system.md"


class WorkerError(Exception):
    """Worker yaşam döngüsü sorunlarında fırlatılır."""


def _pid_alive(pid: int) -> bool:
    if os.name == "nt":
        try:
            import ctypes

            process_query_limited_information = 0x1000
            still_active = 259
            handle = ctypes.windll.kernel32.OpenProcess(
                process_query_limited_information, False, int(pid)
            )
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return False
                return int(code.value) == still_active
            finally:
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False
    except Exception:
        return False


class WorkerLock:
    def __init__(self, path: Path):
        self.path = path

    def info(self) -> dict[str, Any] | None:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def acquire(self) -> dict[str, Any]:
        existing = self.info()
        if existing and isinstance(existing.get("pid"), int) and _pid_alive(existing["pid"]):
            raise WorkerError(f"Worker zaten çalışıyor (pid {existing['pid']})")
        if self.path.exists():
            try:
                self.path.unlink()
            except OSError:
                pass
        value = {"pid": os.getpid(), "started_at": utc_now(), "heartbeat": utc_now()}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(value), encoding="utf-8")
        return value

    def heartbeat(self) -> None:
        value = self.info() or {}
        if value.get("pid") != os.getpid():
            return
        value["heartbeat"] = utc_now()
        try:
            self.path.write_text(json.dumps(value), encoding="utf-8")
        except OSError:
            pass

    def release(self) -> None:
        value = self.info() or {}
        if value.get("pid") == os.getpid():
            try:
                self.path.unlink()
            except OSError:
                pass


def _next_midnight_seconds() -> int:
    now = datetime.now(timezone.utc)
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(60, int((tomorrow - now).total_seconds()))


def _heartbeat_recent(value: Any, seconds: int = 60) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return (datetime.now(timezone.utc) - parsed).total_seconds() <= seconds


def _backoff_seconds(attempt: int, base: float = 2.0, ceiling: float = 60.0) -> int:
    value = min(ceiling, base ** max(1, attempt))
    return max(1, int(value + random.uniform(0, 1.0)))


class Worker:
    def __init__(
        self,
        store: Store,
        config: Config,
        *,
        provider: Provider | None = None,
        provider_factory: Callable[[Config, str], Provider] | None = None,
        fallback_factory: Callable[[str], Any] | None = None,
        log: Callable[[str], None] | None = None,
    ):
        self.store = store
        self.config = config
        self.provider = provider
        self.provider_factory = provider_factory
        # Injected providers (including offline tests) never implicitly make live requests.
        self.fallback_factory = fallback_factory
        self.log = log or (lambda _message: None)
        self.lock = WorkerLock(config.data_dir / "worker.lock")
        self.stop_flag = config.data_dir / "worker.stop"
        self.store.set_vault_target(vault_target(config))

    def _get_provider(self, model: str) -> Provider:
        if self.provider is not None and model == self.config.model_name:
            return self.provider
        if self.provider_factory is not None:
            return self.provider_factory(self.config, model)
        raise WorkerError("Bağımsız bellek modeli devre dışı.")

    def _get_route_provider(self, route: str) -> tuple[Any, str]:
        if route.startswith("openai-codex/"):
            model = route.split("/", 1)[1]
            if self.fallback_factory is None:
                raise ProviderError(
                    "codex_unavailable",
                    "Codex fallback yapılandırılmadı",
                )
            return self.fallback_factory(model), model
        return self._get_provider(route), route

    def run_once(self) -> bool:
        # Keep every queued, retrying or leased job unchanged for intentional local review.
        return False

    def run_forever(self, poll_seconds: int | None = None) -> int:
        self.log("Bağımsız bellek worker'ı kaldırıldı. Etkin oturumda remember kullanın.")
        return 0

    def process_job(self, job: dict[str, Any]) -> None:
        raise WorkerError("Eski bellek işleri otomatik işlenemez; kuyruk korunuyor.")

    def _blocked_reason(
        self,
        job: dict[str, Any],
        payload: dict[str, Any],
        *,
        check_budget: bool = False,
    ) -> str | None:
        try:
            current = load_config(self.config.path)
        except Exception:
            return "invalid-config"
        if not current.exists or not current.is_enabled:
            return "mode-off"
        if not current.learn:
            return "learning-off"
        for item in payload.get("evidence", []):
            if item.get("role") == "user" and (is_temporary(item["text"]) or is_one_off_approval(item["text"])):
                return "one-off"
        project_id = payload.get("project", {}).get("id")
        if not project_id or not current.project_allowed(project_id):
            return "project-not-allowed"
        pause = self.store.pause_state(project_id)
        if pause["global"]:
            return "global-paused"
        if pause["project"]:
            return "project-paused"
        scope = self.store.get_scope("project", project_id)
        if int(scope.get("epoch", 0)) != int(job.get("scope_epoch", 0)):
            return "scope-changed"
        if check_budget and self.store.calls_today() >= current.limits.daily_calls:
            return "budget"
        return None

    def _build_messages(self, payload: dict[str, Any]) -> list[dict[str, str]]:
        system = PROMPT_PATH.read_text(encoding="utf-8")
        evidence = []
        for item in payload.get("evidence", []):
            if item.get("role") == "user":
                evidence.append({"id": item["id"], "role": "user", "text": item.get("text", "")})
        user_value = {"evidence": evidence}

        user_text = json.dumps(user_value, ensure_ascii=False)
        limit = self.config.limits.max_input_bytes
        if len(user_text.encode("utf-8")) > limit:
            user_value = {"evidence": _trim_payload(user_value, limit)["evidence"]}
            user_text = json.dumps(user_value, ensure_ascii=False)
        return [{"role": "system", "content": system}, {"role": "user", "content": user_text}]

    def _send(self, job, provider, route, messages, schema, key, fmt, detail) -> Completion:
        self._renew(job)
        reason = self._blocked_reason(job, json.loads(job["payload_json"]), check_budget=True)
        if reason == "budget":
            raise ProviderError("budget", "Günlük çağrı bütçesine ulaşıldı")
        if reason:
            raise ProviderError("forbidden", "Bellek gönderimi engellendi: " + reason)
        is_codex_route = route.startswith("openai-codex/")
        expected_model = route.split("/", 1)[1] if is_codex_route else route
        try:
            completion = provider.complete(
                messages,
                schema,
                idempotency_key=key,
                max_tokens=self.config.limits.max_output_tokens,
                response_format=fmt,
            )
            if is_codex_route and completion.model != expected_model:
                raise ProviderError(
                    "model_mismatch",
                    f"Codex yanıt modeli beklenenle uyuşmuyor: {completion.model!r}",
                )
        except ProviderError as exc:
            self.store.record_call()
            self.store.add_audit(
                "provider_error",
                job_id=job["id"],
                status=exc.kind,
                model=route,
                request_id=exc.request_id,
                detail=detail,
            )
            raise
        completion.requested_model = route
        completion.format_used = fmt
        inputs = _token(completion.usage, "prompt_tokens")
        outputs = _token(completion.usage, "completion_tokens")
        self.store.record_call(inputs, outputs)
        self.store.add_audit(
            "provider_response",
            job_id=job["id"],
            model=route,
            returned_model=completion.model,
            request_id=completion.request_id,
            finish_reason=completion.finish_reason,
            input_tokens=inputs,
            output_tokens=outputs,
            detail=detail,
        )
        return completion

    def _call_with_fallback(
        self,
        messages,
        schema,
        base_key,
        job,
        *,
        repair=None,
        repair_messages=None,
    ) -> Completion:
        routes = [
            self.config.model_name,
            *self.config.fallback_models,
            *(f"openai-codex/{model}" for model in self.config.codex_fallback_models),
        ]
        start = routes.index(repair.requested_model) if repair and repair.requested_model in routes else 0
        for index in range(start, len(routes)):
            route = routes[index]
            # A local adapter failure is configuration-wide and stops the chain.
            provider, model = self._get_route_provider(route)
            key = base_key if index == 0 else f"{base_key}:{model}"
            is_codex_route = route.startswith("openai-codex/")
            try:
                if repair is not None and index == start and repair.requested_model == route:
                    return self._send(
                        job, provider, route, repair_messages, schema, f"{key}:repair1", repair.format_used, "repair"
                    )
                try:
                    return self._send(job, provider, route, messages, schema, f"{key}:schema", "json_schema", "json_schema")
                except ProviderError as exc:
                    if is_codex_route or exc.kind != "unsupported_schema":
                        raise
                prompt = "Return only one JSON object matching this schema exactly:\n"
                fallback = messages + [{"role": "user", "content": prompt + json.dumps(schema["schema"], ensure_ascii=False)}]
                return self._send(job, provider, route, fallback, schema, f"{key}:json", "json_object", "json_object-fallback")
            except ProviderError as exc:
                lowered_code = str(exc.code or "").lower()
                lowered_message = str(exc.message or "").lower()
                quota_exhausted = (
                    exc.kind == "quota"
                    or exc.status == 402
                    or lowered_code in QUOTA_ERROR_CODES
                    or any(marker in lowered_message for marker in QUOTA_MESSAGE_MARKERS)
                )
                forbidden = (
                    lowered_code in FORBIDDEN_ERROR_CODES
                    or lowered_code in ACCESS_FORBIDDEN_CODES
                    or (exc.kind == "forbidden" and not quota_exhausted)
                    or (exc.status == 403 and not quota_exhausted)
                )
                unavailable = not forbidden and (
                    quota_exhausted
                    or exc.kind in {
                        "auth", "quota", "rate_limit", "network", "timeout", "server", "model_unavailable",
                        "empty_completion",
                    }
                    or (exc.kind == "http" and (exc.status in {402, 404, 408, 429} or exc.retryable))
                )
                if not unavailable or index + 1 == len(routes):
                    raise
        raise AssertionError("Model rotası bulunamadı")

    def _parse_with_repair(
        self,
        completion: Completion,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        base_key: str,
        job: dict[str, Any],
    ) -> tuple[dict[str, Any], Completion]:
        try:
            return validate_output(json.loads(completion.text), self.config.limits.max_candidates_per_request), completion
        except (json.JSONDecodeError, SchemaError) as first_error:
            repair_messages = messages + [
                {"role": "assistant", "content": completion.text[:6000]},
                {
                    "role": "user",
                    "content": (
                        "Your previous answer was not valid for the schema. Error: "
                        + str(first_error)[:500]
                        + "\nReturn only one corrected JSON object. Do not add prose."
                    ),
                },
            ]
            repaired = self._call_with_fallback(
                messages, schema, base_key, job, repair=completion, repair_messages=repair_messages,
            )
            return validate_output(json.loads(repaired.text), self.config.limits.max_candidates_per_request), repaired

    def _renew(self, job: dict[str, Any]) -> None:
        owner = job.get("lease_owner") or f"worker:{os.getpid()}"
        try:
            self.store.touch_lease(job["id"], owner, self.config.queue.lease_seconds)
        except Exception:
            pass

    def _handle_provider_error(self, job: dict[str, Any], exc: ProviderError) -> None:
        job_id = job["id"]
        attempts = int(job.get("attempts", 0))
        max_attempts = int(job.get("max_attempts", self.config.limits.max_attempts))
        if exc.kind == "budget":
            delay = _next_midnight_seconds()
            self.store.retry_job(job_id, error=exc.message, error_kind="budget", delay_seconds=delay)
            self.store.add_audit("job_budget_hold", job_id=job_id, status="retry", detail=f"next attempt in {delay}s")
            return
        if exc.kind in {
            "auth",
            "forbidden",
            "quota",
            "model_mismatch",
            "idempotency",
            "missing_key",
            "codex_unavailable",
            "model_unavailable",
        }:
            self.store.finish_job(job_id, "review", error=exc.message, error_kind=exc.kind, review_reason=exc.kind)
            self.store.add_audit("job_review", job_id=job_id, status="review", detail=exc.kind)
            return
        if exc.kind in {"invalid_request", "unsupported_parameter", "unsupported_schema", "empty_completion", "truncated", "invalid_response"}:
            self.store.finish_job(job_id, "review", error=exc.message, error_kind=exc.kind, review_reason=exc.kind)
            self.store.add_audit("job_review", job_id=job_id, status="review", detail=exc.kind)
            return
        if not exc.retryable or attempts >= max_attempts:
            self.store.finish_job(job_id, "failed", error=exc.message, error_kind=exc.kind)
            self.store.add_audit("job_failed", job_id=job_id, status="failed", detail=exc.kind)
            return
        delay = exc.retry_after if exc.retry_after is not None else _backoff_seconds(attempts)
        self.store.retry_job(job_id, error=exc.message, error_kind=exc.kind, delay_seconds=delay)
        self.store.add_audit("job_retry", job_id=job_id, status="retry", detail=f"{exc.kind} in {delay}s")


def _token(usage: dict[str, Any], key: str) -> int | None:
    value = usage.get(key)
    return int(value) if isinstance(value, int) else None


def _trim_payload(value: dict[str, Any], limit: int) -> dict[str, Any]:
    """Alıntılanan kullanıcı metnini kısaltmadan önce düşük öncelikli bağlamı düşür."""
    evidence = list(value.get("evidence", []))
    without_context = [item for item in evidence if item.get("role") == "user"]
    if without_context:
        evidence = without_context
    while evidence:
        encoded = json.dumps(
            {"evidence": evidence, "project": value.get("project"), "session_id": value.get("session_id"), "turn_id": value.get("turn_id")},
            ensure_ascii=False,
        ).encode("utf-8")
        if len(encoded) <= limit:
            break
        longest = max(range(len(evidence)), key=lambda i: len(evidence[i].get("text", "")))
        text = evidence[longest].get("text", "")
        if len(text) <= 500:
            evidence.pop(longest)
        else:
            evidence[longest] = {**evidence[longest], "text": text[: max(500, len(text) // 2)]}
    result = dict(value)
    result["evidence"] = evidence
    return result


def worker_status(config: Config) -> dict[str, Any]:
    lock = WorkerLock(config.data_dir / "worker.lock")
    info = lock.info()
    heartbeat_recent = bool(info and _heartbeat_recent(info.get("heartbeat")))
    alive = bool(info and isinstance(info.get("pid"), int) and _pid_alive(info["pid"])) or heartbeat_recent
    return {
        "lock": info,
        "alive": alive,
        "heartbeat_recent": heartbeat_recent,
        "stop_flag": (config.data_dir / "worker.stop").exists(),
    }
