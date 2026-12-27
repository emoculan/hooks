"""Persist a concise, deliberately selected observation from the active agent."""

from __future__ import annotations

import json
import re
from typing import Any, TextIO

from .config import Config, ConfigError, load_config
from .masking import contains_secret, normalize_ws
from .policy import has_injection, is_global_scope, is_one_off_approval, is_project_scope, is_temporary
from .store import Store, StoreError, scope_key, sha256_text, utc_now
from .vault import vault_target


KINDS = {"preference", "decision", "fact", "procedure", "pitfall"}
SOURCES = {"user", "repo", "tool", "web"}
MAX_INPUT = 16000


def read_selection(stream: TextIO) -> dict[str, Any]:
    raw = stream.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise ConfigError("Bellek seçimi fazla uzun.")
    try:
        selection = json.loads(raw)
    except json.JSONDecodeError:
        raise ConfigError("stdin üzerinden kısa bir JSON bellek seçimi gerekli.") from None
    if not isinstance(selection, dict):
        raise ConfigError("Bellek seçimi bir JSON nesnesi olmalı.")
    return selection


def remember(
    store: Store,
    config: Config,
    project_id: str,
    session_id: str,
    selection: dict[str, Any],
) -> dict[str, Any]:
    """Validate the current session and commit evidence plus record atomically."""
    config = load_config(config.path)
    if not config.exists or not config.capture_enabled or not config.project_allowed(project_id):
        raise ConfigError("Bu projede bilinçli bellek kaydı kapalı veya izinli değil.")
    if not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,200}", session_id):
        raise ConfigError("Geçerli bir etkin oturum kimliği gerekli.")
    fields = {"key", "title", "statement", "kind", "evidence", "source", "scope", "replaces"}
    if selection.keys() - fields:
        raise ConfigError("Bellek seçiminde desteklenmeyen alan var.")
    values: dict[str, str] = {}
    for field, limit in (("key", 80), ("title", 200), ("statement", 1600), ("evidence", 800)):
        raw = selection.get(field)
        if not isinstance(raw, str) or not raw.strip() or len(raw) > limit:
            raise ConfigError(f"Geçersiz veya fazla uzun alan: {field}.")
        if contains_secret(raw) or has_injection(raw):
            raise ConfigError("Bellek seçimi hassas veri veya talimat enjeksiyonu içeriyor.")
        values[field] = normalize_ws(raw)
    key = values["key"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,79}", key):
        raise ConfigError("key küçük ASCII harf, rakam, nokta, tire veya alt çizgiden oluşmalı.")
    title, statement, evidence = values["title"], values["statement"], values["evidence"]
    if any(is_temporary(text) or is_one_off_approval(text) for text in (title, statement, evidence)):
        raise ConfigError("Geçici talimat veya tek seferlik onay kalıcı belleğe yazılamaz.")
    kind = selection.get("kind")
    source = selection.get("source")
    scope = selection.get("scope", "project")
    replaces = selection.get("replaces")
    if not isinstance(kind, str) or kind not in KINDS:
        raise ConfigError("kind geçersiz.")
    if not isinstance(source, str) or source not in SOURCES:
        raise ConfigError("source user, repo, tool veya web olmalı.")
    if scope not in ("project", "global"):
        raise ConfigError("scope project veya global olmalı.")
    if replaces is not None and (not isinstance(replaces, str) or len(replaces) > 80):
        raise ConfigError("replaces geçersiz.")
    if kind in {"preference", "decision"} and source != "user":
        raise ConfigError("Tercih ve kararlar açık kullanıcı kanıtı gerektirir.")
    if scope == "global" and (
        not config.global_scope_enabled or source != "user" or not is_global_scope(evidence) or is_project_scope(evidence)
    ):
        raise ConfigError("Global kapsam açık ve çelişkisiz kullanıcı talimatı gerektirir.")
    if scope == "project" and source == "user" and is_global_scope(evidence):
        raise ConfigError("Kullanıcı kanıtındaki global kapsamı açıkça seçin.")

    target = project_id if scope == "project" else None
    now = utc_now()
    with store.transaction() as conn:
        session = conn.execute("SELECT project_id, ended_at FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if not session or session["project_id"] != project_id or session["ended_at"]:
            raise ConfigError("Oturum bu izinli projenin etkin kayıtlı oturumu değil.")
        current = load_config(config.path)
        if (not current.exists or not current.capture_enabled or not current.project_allowed(project_id)
                or (scope == "global" and not current.global_scope_enabled)):
            raise ConfigError("Bellek kayıt izni değişti.")
        paused = conn.execute(
            "SELECT 1 FROM scope_epochs WHERE scope_key IN (?, 'global') AND paused = 1",
            (scope_key("project", project_id),),
        ).fetchone()
        if paused:
            raise ConfigError("Bellek kaydı duraklatılmış.")
        if store.is_tombstoned_conn(conn, scope, target, key, sha256_text(statement)):
            raise StoreError("Bu konu unutulmuş. Açık kullanıcı izniyle relearn gerekir.")
        active = conn.execute(
            "SELECT * FROM memories WHERE scope = ? AND project_id IS ? AND canonical_key = ? AND status = 'active'",
            (scope, target, key),
        ).fetchall()
        if len(active) > 1:
            raise StoreError("Aynı anahtarda birden fazla etkin kayıt var; önce kayıtları inceleyin.")
        old = active[0] if active else None
        same = old and old["statement"] == statement and old["title"] == title and old["kind"] == kind
        if not same and old and (replaces != old["id"] or (old["pinned"] and source != "user")):
            raise StoreError("Etkin kayıt değişti veya sabitlenmiş; kayıt kimliğini ve kanıtı inceleyin.")
        if not old and replaces:
            raise StoreError("Değiştirilecek etkin kayıt bulunamadı.")

        evidence_id = store.insert_evidence(
            conn=conn,
            project_id=project_id,
            session_id=session_id,
            turn_id=None,
            # The current agent supplies this excerpt. Never impersonate a direct user event.
            source_role="assistant",
            source_event=f"agent-remember:{source}",
            source_hash=sha256_text(f"agent-remember|{project_id}|{session_id}|{scope}|{key}|{evidence}"),
            quote=evidence,
            captured_at=now,
        )
        if same:
            memory_id = old["id"]
        else:
            memory_id = store.insert_memory(conn, {
                "canonical_key": key,
                "scope": scope,
                "project_id": target,
                "title": title,
                "statement": statement,
                "kind": kind,
                "status": "active",
                "origin": "explicit" if source == "user" else "verified",
                "revision": int(old["revision"]) + 1 if old else 1,
                "pinned": bool(old and old["pinned"]),
                "supersedes_id": old["id"] if old else None,
                "branch": old["branch"] if old else None,
                "path_glob": old["path_glob"] if old else None,
                "source_order": now,
                "source_at": now,
                "last_verified_at": now,
            })
            if old:
                store.supersede(conn, old["id"], memory_id)
        store.link_evidence(conn, memory_id, evidence_id)
    store.set_vault_target(vault_target(current))
    store.render_views()
    return {"id": memory_id, "scope": scope, "status": "active", "changed": not bool(same)}
