"""SQLite storage for evidence, memories, queue jobs and audit data.

The database is the source of truth.  Markdown files under ``views/`` are
generated read-only views that are replaced atomically after commits.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import uuid
from collections import Counter
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterator, Sequence

from .config import SCHEMA_VERSION
from .masking import contains_secret, mask_text, normalize_ws
from .vault import GLOBAL_NOTE_PATH, VaultError, VaultTarget, managed_markdown, project_note_path, sync_managed_views


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def new_id() -> str:
    return str(uuid.uuid4())


def _directory_id(root: Path) -> str:
    identity = subprocess.check_output(
        ["/usr/bin/stat", "-c", "%i:%.9W", "--", str(root)], env={"LC_ALL": "C"},
        text=True, stderr=subprocess.DEVNULL, timeout=2).strip()
    if (not re.fullmatch(r"[1-9]\d*:[1-9]\d*\.\d{9}", identity)
            or not root.is_dir() or root.resolve(strict=True) != root):
        raise ValueError("Unverified directory identity")
    return identity


def current_directory_owner(row: sqlite3.Row | None, data_dir: Path) -> dict[str, Any] | None:
    """Do not inject a previous occupant's notes while the directory watcher catches up."""
    if not row or row["canonical_key"].startswith("archived:"):
        return None
    try:
        registry = Path.home() / ".local/state/coding-project-sync/registry.json"
        marker = data_dir / "managed-collection.json"
        if registry.is_symlink() or marker.is_symlink():
            return None
        try:
            pin = json.loads(marker.read_text())
            collection = Path(pin["collection"])
            if not collection.is_absolute() or pin["version"] != 1:
                return None
            if not row["root_hint"]:
                return None
            if not Path(row["root_hint"]).is_relative_to(collection):
                return dict(row)
        except FileNotFoundError:
            pin = None
        try:
            data = json.loads(registry.read_text())
        except FileNotFoundError:
            return None if pin else dict(row)
        if pin and any(data[k] != pin[k] for k in ("version", "collection", "root_id")):
            return None
        if row["root_hint"]:
            root = Path(row["root_hint"])
            collection = Path(data["collection"])
            if not collection.is_absolute() or not isinstance(data["entries"], dict):
                return None
            if root != collection and root.is_relative_to(collection):
                if data["version"] != 1 or data["root_id"] != _directory_id(collection):
                    return None
                owner = data["entries"].get(_directory_id(root))
                if (not isinstance(owner, dict) or owner["phase"] != "live" or owner["path"] != str(root)
                        or owner.get("agent") != row["id"]):
                    return None
    except (ValueError, OSError, TypeError, KeyError, subprocess.SubprocessError):
        return None
    return dict(row)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def scope_key(scope: str, project_id: str | None) -> str:
    if scope == "global":
        return "global"
    if not project_id:
        raise ValueError("project scope requires a project_id")
    return f"project:{project_id.lower()}"


SCHEMA = r"""
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    canonical_key TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    root_hint TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS project_aliases (
    alias_key TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scope_epochs (
    scope_key TEXT PRIMARY KEY,
    epoch INTEGER NOT NULL DEFAULT 0,
    paused INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    schema_version INTEGER NOT NULL DEFAULT 1,
    revision INTEGER NOT NULL DEFAULT 1,
    canonical_key TEXT NOT NULL,
    scope TEXT NOT NULL CHECK (scope IN ('global', 'project')),
    project_id TEXT REFERENCES projects(id),
    title TEXT NOT NULL,
    statement TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('preference', 'decision', 'fact', 'procedure', 'pitfall')),
    status TEXT NOT NULL CHECK (status IN ('candidate', 'active', 'conflicted', 'superseded')),
    origin TEXT NOT NULL CHECK (origin IN ('explicit', 'inferred', 'verified', 'user-edit')),
    branch TEXT,
    path_glob TEXT,
    pinned INTEGER NOT NULL DEFAULT 0,
    supersedes_id TEXT,
    conflict_group TEXT,
    source_order TEXT NOT NULL,
    source_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_verified_at TEXT,
    expires_at TEXT,
    extractor_version TEXT,
    prompt_version TEXT,
    requested_model TEXT,
    returned_model TEXT,
    CHECK ((scope = 'global' AND project_id IS NULL) OR (scope = 'project' AND project_id IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS memories_scope ON memories(scope, project_id, status);
CREATE INDEX IF NOT EXISTS memories_key ON memories(scope, project_id, canonical_key, status);
CREATE INDEX IF NOT EXISTS memories_updated ON memories(updated_at DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    title,
    statement,
    canonical_key,
    content='memories',
    content_rowid='rowid',
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, title, statement, canonical_key)
    VALUES (new.rowid, new.title, new.statement, new.canonical_key);
END;

CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, title, statement, canonical_key)
    VALUES ('delete', old.rowid, old.title, old.statement, old.canonical_key);
END;

CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, title, statement, canonical_key)
    VALUES ('delete', old.rowid, old.title, old.statement, old.canonical_key);
    INSERT INTO memories_fts(rowid, title, statement, canonical_key)
    VALUES (new.rowid, new.title, new.statement, new.canonical_key);
END;

CREATE TABLE IF NOT EXISTS evidence (
    id TEXT PRIMARY KEY,
    project_id TEXT,
    session_id TEXT,
    turn_id TEXT,
    source_role TEXT NOT NULL CHECK (source_role IN ('user', 'assistant', 'tool', 'repo', 'web', 'system', 'cli')),
    source_event TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    quote TEXT NOT NULL,
    quote_hash TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    redaction_count INTEGER NOT NULL DEFAULT 0,
    UNIQUE (source_hash, quote_hash, source_role)
);

CREATE INDEX IF NOT EXISTS evidence_project ON evidence(project_id, captured_at DESC);

CREATE TABLE IF NOT EXISTS memory_evidence (
    memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    evidence_id TEXT NOT NULL REFERENCES evidence(id) ON DELETE CASCADE,
    PRIMARY KEY (memory_id, evidence_id)
);

CREATE TABLE IF NOT EXISTS revisions (
    id TEXT PRIMARY KEY,
    memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    snapshot_json TEXT NOT NULL,
    reason TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS revisions_memory ON revisions(memory_id, revision);

CREATE TABLE IF NOT EXISTS tombstones (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    project_id TEXT,
    canonical_key TEXT NOT NULL,
    statement_hash TEXT,
    reason TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS tombstones_lookup ON tombstones(scope, project_id, canonical_key);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'learn',
    project_id TEXT,
    scope_key TEXT NOT NULL,
    session_id TEXT,
    turn_id TEXT,
    payload_json TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('queued', 'leased', 'retry', 'done', 'failed', 'review', 'cancelled')),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    available_at TEXT NOT NULL,
    lease_owner TEXT,
    lease_expires_at TEXT,
    last_error TEXT,
    last_error_kind TEXT,
    review_reason TEXT,
    scope_epoch INTEGER NOT NULL DEFAULT 0,
    source_order TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status, available_at, created_at);
CREATE INDEX IF NOT EXISTS jobs_project ON jobs(project_id, status);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    project_id TEXT,
    cwd TEXT,
    started_at TEXT,
    last_seen_at TEXT,
    last_source TEXT,
    ended_at TEXT,
    compact_at TEXT,
    interrupted_at TEXT
);

CREATE TABLE IF NOT EXISTS turns (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    turn_id TEXT NOT NULL,
    project_id TEXT,
    cwd TEXT,
    user_prompt TEXT,
    assistant_message TEXT,
    user_prompt_hash TEXT,
    assistant_hash TEXT,
    source_at TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    job_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (session_id, turn_id)
);

CREATE TABLE IF NOT EXISTS checkpoints (
    id TEXT PRIMARY KEY,
    session_id TEXT,
    turn_id TEXT,
    project_id TEXT,
    event TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit (
    id TEXT PRIMARY KEY,
    job_id TEXT,
    event TEXT NOT NULL,
    status TEXT,
    model TEXT,
    returned_model TEXT,
    request_id TEXT,
    finish_reason TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    detail TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS audit_created ON audit(created_at DESC);

CREATE TABLE IF NOT EXISTS usage (
    day TEXT PRIMARY KEY,
    calls INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS context_events (
    session_id TEXT NOT NULL,
    event TEXT NOT NULL,
    message_hash TEXT NOT NULL,
    memory_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (session_id, event, message_hash, memory_id, revision)
);
"""


class StoreError(Exception):
    """Raised for storage-level errors."""


class ScopeChanged(StoreError):
    """Raised when a queued job belongs to an older scope generation."""


class Store:
    def __init__(self, path: str | Path, *, vault: VaultTarget | None = None):
        self.path = Path(path)
        self.vault = vault

    def set_vault_target(self, vault: VaultTarget | None) -> None:
        self.vault = vault

    @contextmanager
    def connect(self, *, initialize: bool = False) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA secure_delete = ON")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA temp_store = MEMORY")
        if initialize:
            conn.execute("PRAGMA journal_mode = WAL")
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def init(self) -> None:
        with self.connect(initialize=True) as conn:
            conn.executescript(SCHEMA)
            row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES ('schema_version', ?)",
                    (str(SCHEMA_VERSION),),
                )
            elif int(row["value"]) != SCHEMA_VERSION:
                raise StoreError(
                    f"Veritabanı şeması {row['value']} sürümünde; bu araç {SCHEMA_VERSION} bekliyor."
                )
            conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('created_at', ?)", (utc_now(),))

    # ---------------------------------------------------------------- projects
    def get_or_create_project(self, canonical_key: str, display_name: str, root_hint: str) -> str:
        with self.transaction() as conn:
            # Project registration and imports must not resolve a reused path
            # to its previous owner while the registry is unavailable or stale.
            rows = conn.execute(
                """SELECT * FROM projects WHERE canonical_key = ? OR id IN
                   (SELECT project_id FROM project_aliases WHERE alias_key = ?)""",
                (canonical_key, canonical_key),
            ).fetchall()
            if rows:
                if len(rows) != 1 or not current_directory_owner(rows[0], self.path.parent):
                    raise StoreError("Cannot verify managed project owner")
                project_id = rows[0]["id"]
            else:
                project_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "agent-memory:" + canonical_key))
                # A moved or archived project retains its UUID even when the path is reused.
                if conn.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                    project_id = new_id()
                conn.execute(
                    "INSERT INTO projects(id, canonical_key, display_name, root_hint, created_at) VALUES (?, ?, ?, ?, ?)",
                    (project_id, canonical_key, display_name, root_hint, utc_now()),
                )
            conn.execute(
                "INSERT OR IGNORE INTO project_aliases(alias_key, project_id, created_at) VALUES (?, ?, ?)",
                (canonical_key, project_id, utc_now()),
            )
        return project_id

    def find_project_by_key(self, canonical_key: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE canonical_key = ?", (canonical_key,)
            ).fetchone()
        return current_directory_owner(row, self.path.parent)

    def find_project_by_id(self, project_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id.lower(),)).fetchone()
        return dict(row) if row else None

    def add_alias(self, alias_key: str, project_id: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO project_aliases(alias_key, project_id, created_at) VALUES (?, ?, ?)",
                (alias_key, project_id, utc_now()),
            )

    def list_projects(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT p.*, 
                       (SELECT COUNT(*) FROM memories m WHERE m.project_id = p.id) AS memory_count
                FROM projects p WHERE p.canonical_key NOT LIKE 'archived:%'
                ORDER BY p.display_name COLLATE NOCASE
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def project_for_path_alias(self, alias_key: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT p.* FROM project_aliases a JOIN projects p ON p.id = a.project_id
                WHERE a.alias_key = ?
                """,
                (alias_key,),
            ).fetchone()
        return current_directory_owner(row, self.path.parent)

    # ------------------------------------------------------------ scope epochs
    def ensure_scope(self, scope: str, project_id: str | None) -> int:
        key = scope_key(scope, project_id)
        with self.transaction() as conn:
            row = conn.execute("SELECT epoch FROM scope_epochs WHERE scope_key = ?", (key,)).fetchone()
            if row:
                return int(row["epoch"])
            conn.execute(
                "INSERT INTO scope_epochs(scope_key, epoch, paused, updated_at) VALUES (?, 0, 0, ?)",
                (key, utc_now()),
            )
        return 0

    def get_scope(self, scope: str, project_id: str | None) -> dict[str, Any]:
        key = scope_key(scope, project_id)
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM scope_epochs WHERE scope_key = ?", (key,)).fetchone()
        return dict(row) if row else {"scope_key": key, "epoch": 0, "paused": 0}

    def pause_state(self, project_id: str) -> dict[str, bool]:
        """Read global and project pause flags in one short query."""
        global_key = "global"
        project_key = f"project:{project_id.lower()}"
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT scope_key, paused FROM scope_epochs WHERE scope_key IN (?, ?)",
                (global_key, project_key),
            ).fetchall()
        values = {row["scope_key"]: bool(row["paused"]) for row in rows}
        return {"global": values.get(global_key, False), "project": values.get(project_key, False)}

    def bump_epoch(self, conn: sqlite3.Connection, scope: str, project_id: str | None) -> int:
        key = scope_key(scope, project_id)
        conn.execute(
            """
            INSERT INTO scope_epochs(scope_key, epoch, paused, updated_at)
            VALUES (?, 1, 0, ?)
            ON CONFLICT(scope_key) DO UPDATE SET epoch = epoch + 1, updated_at = excluded.updated_at
            """,
            (key, utc_now()),
        )
        row = conn.execute("SELECT epoch FROM scope_epochs WHERE scope_key = ?", (key,)).fetchone()
        return int(row["epoch"])

    def set_paused(self, scope: str, project_id: str | None, paused: bool) -> None:
        key = scope_key(scope, project_id)
        self.ensure_scope(scope, project_id)
        with self.transaction() as conn:
            conn.execute(
                "UPDATE scope_epochs SET paused = ?, updated_at = ? WHERE scope_key = ?",
                (1 if paused else 0, utc_now(), key),
            )
            if paused:
                conn.execute(
                    "UPDATE scope_epochs SET epoch = epoch + 1, updated_at = ? WHERE scope_key = ?",
                    (utc_now(), key),
                )

    def is_paused(self, scope: str, project_id: str | None) -> bool:
        return bool(self.get_scope(scope, project_id).get("paused"))

    # ------------------------------------------------------------------ sessions
    def touch_session(self, session_id: str, project_id: str, cwd: str, source: str) -> None:
        now = utc_now()
        with self.transaction() as conn:
            row = conn.execute("SELECT id FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row:
                conn.execute(
                    "UPDATE sessions SET project_id = ?, cwd = ?, last_seen_at = ?, last_source = ?, ended_at = NULL WHERE id = ?",
                    (project_id, cwd, now, source, session_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO sessions(id, project_id, cwd, started_at, last_seen_at, last_source)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (session_id, project_id, cwd, now, now, source),
                )

    def mark_session(self, session_id: str, field: str, value: str | None = None) -> None:
        if field not in {"ended_at", "compact_at", "interrupted_at", "last_seen_at"}:
            raise ValueError(f"unknown session field: {field}")
        with self.transaction() as conn:
            conn.execute(f"UPDATE sessions SET {field} = ? WHERE id = ?", (value or utc_now(), session_id))

    def save_turn(
        self,
        session_id: str,
        turn_id: str,
        project_id: str,
        cwd: str,
        *,
        user_prompt: str | None = None,
        assistant_message: str | None = None,
        source_at: str | None = None,
        status: str | None = None,
    ) -> None:
        now = utc_now()
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM turns WHERE session_id = ? AND turn_id = ?", (session_id, turn_id)
            ).fetchone()
            if row is None:
                conn.execute(
                    """
                    INSERT INTO turns(id, session_id, turn_id, project_id, cwd, user_prompt, assistant_message,
                                      user_prompt_hash, assistant_hash, source_at, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"{session_id}|{turn_id}",
                        session_id,
                        turn_id,
                        project_id,
                        cwd,
                        user_prompt,
                        assistant_message,
                        sha256_text(user_prompt) if user_prompt else None,
                        sha256_text(assistant_message) if assistant_message else None,
                        source_at or now,
                        status or "open",
                        now,
                        now,
                    ),
                )
            else:
                updates: list[str] = ["updated_at = ?"]
                params: list[Any] = [now]
                if user_prompt is not None:
                    updates.append("user_prompt = ?, user_prompt_hash = ?")
                    params.extend([user_prompt, sha256_text(user_prompt)])
                if assistant_message is not None:
                    updates.append("assistant_message = ?, assistant_hash = ?")
                    params.extend([assistant_message, sha256_text(assistant_message)])
                if source_at is not None:
                    updates.append("source_at = ?")
                    params.append(source_at)
                if status is not None:
                    updates.append("status = ?")
                    params.append(status)
                params.extend([session_id, turn_id])
                conn.execute(
                    f"UPDATE turns SET {', '.join(updates)} WHERE session_id = ? AND turn_id = ?",
                    params,
                )

    def get_turn(self, session_id: str, turn_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM turns WHERE session_id = ? AND turn_id = ?", (session_id, turn_id)
            ).fetchone()
        return dict(row) if row else None

    def last_open_turn(self, session_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM turns WHERE session_id = ? AND user_prompt IS NOT NULL
                ORDER BY updated_at DESC LIMIT 1
                """,
                (session_id,),
            ).fetchone()
        return dict(row) if row else None

    def set_turn_job(self, session_id: str, turn_id: str, job_id: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                "UPDATE turns SET job_id = ?, updated_at = ? WHERE session_id = ? AND turn_id = ?",
                (job_id, utc_now(), session_id, turn_id),
            )

    def add_checkpoint(self, session_id: str, turn_id: str | None, project_id: str | None, event: str, note: str = "") -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO checkpoints(id, session_id, turn_id, project_id, event, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (new_id(), session_id, turn_id, project_id, event, note[:500], utc_now()),
            )

    # ------------------------------------------------------------------- evidence
    def insert_evidence(
        self,
        *,
        project_id: str | None,
        session_id: str | None,
        turn_id: str | None,
        source_role: str,
        source_event: str,
        source_hash: str,
        quote: str,
        captured_at: str | None = None,
        redaction_count: int = 0,
        conn: sqlite3.Connection | None = None,
    ) -> str:
        quote = normalize_ws(quote)
        quote_hash = sha256_text(quote)
        with (self.transaction() if conn is None else nullcontext(conn)) as conn:
            row = conn.execute(
                "SELECT id FROM evidence WHERE source_hash = ? AND quote_hash = ? AND source_role = ?",
                (source_hash, quote_hash, source_role),
            ).fetchone()
            if row:
                return row["id"]
            evidence_id = new_id()
            conn.execute(
                """
                INSERT INTO evidence(id, project_id, session_id, turn_id, source_role, source_event,
                                     source_hash, quote, quote_hash, captured_at, redaction_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    evidence_id,
                    project_id,
                    session_id,
                    turn_id,
                    source_role,
                    source_event,
                    source_hash,
                    quote,
                    quote_hash,
                    captured_at or utc_now(),
                    redaction_count,
                ),
            )
        return evidence_id

    def evidence_by_id(self, evidence_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM evidence WHERE id = ?", (evidence_id,)).fetchone()
        return dict(row) if row else None

    def evidence_for_memory(self, memory_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT e.* FROM memory_evidence me JOIN evidence e ON e.id = me.evidence_id
                WHERE me.memory_id = ? ORDER BY e.captured_at
                """,
                (memory_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def link_evidence(self, conn: sqlite3.Connection, memory_id: str, evidence_id: str) -> None:
        conn.execute(
            "INSERT OR IGNORE INTO memory_evidence(memory_id, evidence_id) VALUES (?, ?)",
            (memory_id, evidence_id),
        )

    # ------------------------------------------------------------------- memories
    def insert_memory(self, conn: sqlite3.Connection, record: dict[str, Any]) -> str:
        memory_id = record.get("id") or new_id()
        now = utc_now()
        fields = {
            "id": memory_id,
            "schema_version": record.get("schema_version", SCHEMA_VERSION),
            "revision": int(record.get("revision", 1)),
            "canonical_key": record["canonical_key"],
            "scope": record["scope"],
            "project_id": record.get("project_id"),
            "title": record["title"],
            "statement": record["statement"],
            "kind": record["kind"],
            "status": record.get("status", "candidate"),
            "origin": record.get("origin", "explicit"),
            "branch": record.get("branch"),
            "path_glob": record.get("path_glob"),
            "pinned": 1 if record.get("pinned") else 0,
            "supersedes_id": record.get("supersedes_id"),
            "conflict_group": record.get("conflict_group"),
            "source_order": record.get("source_order") or now,
            "source_at": record.get("source_at"),
            "created_at": record.get("created_at") or now,
            "updated_at": record.get("updated_at") or now,
            "last_verified_at": record.get("last_verified_at"),
            "expires_at": record.get("expires_at"),
            "extractor_version": record.get("extractor_version"),
            "prompt_version": record.get("prompt_version"),
            "requested_model": record.get("requested_model"),
            "returned_model": record.get("returned_model"),
        }
        columns = ", ".join(fields)
        placeholders = ", ".join("?" for _ in fields)
        conn.execute(
            f"INSERT INTO memories({columns}) VALUES ({placeholders})",
            tuple(fields[key] for key in fields),
        )
        self._add_revision(conn, memory_id, fields["revision"], fields, "insert")
        return memory_id

    def _add_revision(
        self,
        conn: sqlite3.Connection,
        memory_id: str,
        revision: int,
        snapshot: dict[str, Any],
        reason: str,
    ) -> None:
        conn.execute(
            "INSERT INTO revisions(id, memory_id, revision, snapshot_json, reason, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (new_id(), memory_id, revision, canonical_json(snapshot), reason, utc_now()),
        )

    def get_memory(self, memory_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        return dict(row) if row else None

    def find_active(
        self, scope: str, project_id: str | None, canonical_key: str
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if scope == "global":
                rows = conn.execute(
                    """
                    SELECT * FROM memories WHERE scope = 'global' AND canonical_key = ? AND status = 'active'
                    ORDER BY updated_at DESC
                    """,
                    (canonical_key,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM memories WHERE scope = 'project' AND project_id = ?
                      AND canonical_key = ? AND status = 'active' ORDER BY updated_at DESC
                    """,
                    (project_id, canonical_key),
                ).fetchall()
        return [dict(row) for row in rows]

    def list_memories(
        self,
        *,
        scope: str | None = None,
        project_id: str | None = None,
        status: str | None = None,
        kind: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if scope == "global":
            clauses.append("scope = 'global'")
        elif scope == "project":
            clauses.append("scope = 'project'")
            if project_id:
                clauses.append("project_id = ?")
                params.append(project_id.lower())
        elif project_id:
            clauses.append("(scope = 'global' OR project_id = ?)")
            params.append(project_id.lower())
        if status:
            clauses.append("status = ?")
            params.append(status)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 5000)))
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM memories {where} ORDER BY pinned DESC, updated_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def active_for_context(self, project_id: str, limit: int = 80) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM memories
                WHERE status = 'active' AND (scope = 'global' OR (scope = 'project' AND project_id = ?))
                ORDER BY pinned DESC, updated_at DESC LIMIT ?
                """,
                (project_id.lower(), max(1, min(limit, 500))),
            ).fetchall()
        return [dict(row) for row in rows]

    def search_memories(
        self,
        query: str,
        *,
        scope: str = "all",
        project_id: str | None = None,
        status: str | None = "active",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        tokens = _fts_tokens(query)
        params: list[Any] = []
        clauses: list[str] = []
        if scope == "global":
            clauses.append("m.scope = 'global'")
        elif scope == "project" and project_id:
            clauses.append("m.scope = 'project' AND m.project_id = ?")
            params.append(project_id.lower())
        elif project_id:
            clauses.append("(m.scope = 'global' OR m.project_id = ?)")
            params.append(project_id.lower())
        if status:
            clauses.append("m.status = ?")
            params.append(status)
        where = " AND ".join(clauses) if clauses else "1=1"
        with self.connect() as conn:
            if tokens:
                match = " OR ".join(f'"{token}"*' for token in tokens)
                sql = f"""
                    SELECT m.*, bm25(memories_fts) AS rank
                    FROM memories_fts f JOIN memories m ON m.rowid = f.rowid
                    WHERE memories_fts MATCH ? AND {where}
                    ORDER BY m.pinned DESC, rank, m.updated_at DESC LIMIT ?
                """
                rows = conn.execute(sql, [match, *params, min(limit, 200)]).fetchall()
            else:
                like = f"%{query.strip()}%"
                sql = f"""
                    SELECT m.*, 0 AS rank FROM memories m
                    WHERE (m.title LIKE ? OR m.statement LIKE ?) AND {where}
                    ORDER BY m.pinned DESC, m.updated_at DESC LIMIT ?
                """
                rows = conn.execute(sql, [like, like, *params, min(limit, 200)]).fetchall()
        return [dict(row) for row in rows]

    def supersede(self, conn: sqlite3.Connection, memory_id: str, new_id_value: str) -> None:
        row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        if not row:
            return
        now = utc_now()
        conn.execute(
            "UPDATE memories SET status = 'superseded', updated_at = ? WHERE id = ?",
            (now, memory_id),
        )
        snapshot = dict(row)
        snapshot["status"] = "superseded"
        snapshot["updated_at"] = now
        self._add_revision(conn, memory_id, int(row["revision"]), snapshot, "superseded")

    # ---------------------------------------------------------------------- jobs
    def enqueue_job(
        self,
        *,
        project_id: str,
        scope: str,
        session_id: str,
        turn_id: str,
        payload: dict[str, Any],
        source_order: str,
        window_hash: str,
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        scope = scope_key(scope, project_id)
        epoch = self.ensure_scope("project", project_id)
        with self.transaction() as conn:
            row = conn.execute("SELECT epoch FROM scope_epochs WHERE scope_key = ?", (scope,)).fetchone()
            epoch = int(row["epoch"]) if row else 0
            payload = dict(payload)
            if "global_epoch" not in payload:
                global_row = conn.execute(
                    "SELECT epoch FROM scope_epochs WHERE scope_key = 'global'"
                ).fetchone()
                payload["global_epoch"] = int(global_row["epoch"]) if global_row else 0
            idem = sha256_text(
                f"learn|{project_id}|{session_id}|{turn_id}|{window_hash}|{payload.get('extractor_version', '')}"
            )
            existing = conn.execute(
                "SELECT payload_json FROM jobs WHERE idempotency_key = ?", (idem,)
            ).fetchone()
            if existing:
                try:
                    old_payload = json.loads(existing["payload_json"])
                    if "global_epoch" in old_payload:
                        payload["global_epoch"] = old_payload["global_epoch"]
                except (json.JSONDecodeError, TypeError):
                    pass
            payload_json = canonical_json(payload)
            payload_hash = sha256_text(payload_json)
            now = utc_now()
            conn.execute(
                """
                INSERT INTO jobs(id, kind, project_id, scope_key, session_id, turn_id, payload_json, payload_hash,
                                 idempotency_key, status, attempts, max_attempts, available_at, scope_epoch,
                                 source_order, created_at, updated_at)
                VALUES (?, 'learn', ?, ?, ?, ?, ?, ?, ?, 'queued', 0, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(idempotency_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    payload_hash = excluded.payload_hash,
                    updated_at = excluded.updated_at
                WHERE jobs.status IN ('queued', 'retry')
                """,
                (
                    new_id(),
                    project_id,
                    scope,
                    session_id,
                    turn_id,
                    payload_json,
                    payload_hash,
                    idem,
                    max_attempts,
                    now,
                    epoch,
                    source_order,
                    now,
                    now,
                ),
            )
            job = conn.execute("SELECT * FROM jobs WHERE idempotency_key = ?", (idem,)).fetchone()
        return dict(job)

    def claim_job(self, owner: str, lease_seconds: int = 120) -> dict[str, Any] | None:
        now = utc_now()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE jobs SET status = 'retry', lease_owner = NULL, lease_expires_at = NULL,
                                available_at = ?, last_error = 'lease expired', last_error_kind = 'lease'
                WHERE status = 'leased' AND lease_expires_at IS NOT NULL AND lease_expires_at < ?
                """,
                (now, now),
            )
            while True:
                row = conn.execute(
                    """
                    SELECT * FROM jobs
                    WHERE status IN ('queued', 'retry') AND available_at <= ?
                    ORDER BY created_at, id LIMIT 1
                    """,
                    (now,),
                ).fetchone()
                if row is None:
                    return None
                if int(row["attempts"]) >= int(row["max_attempts"]):
                    conn.execute(
                        """
                        UPDATE jobs SET status = 'failed', last_error = 'max attempts reached',
                                        last_error_kind = 'attempts', updated_at = ?, completed_at = ?
                        WHERE id = ?
                        """,
                        (now, now, row["id"]),
                    )
                    continue
                break
            expires = _future_iso(lease_seconds)
            conn.execute(
                """
                UPDATE jobs SET status = 'leased', attempts = attempts + 1, lease_owner = ?,
                                lease_expires_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (owner, expires, now, row["id"]),
            )
            claimed = conn.execute("SELECT * FROM jobs WHERE id = ?", (row["id"],)).fetchone()
        return dict(claimed) if claimed else None

    def touch_lease(self, job_id: str, owner: str, lease_seconds: int = 120) -> None:
        with self.transaction() as conn:
            conn.execute(
                "UPDATE jobs SET lease_expires_at = ?, updated_at = ? WHERE id = ? AND lease_owner = ?",
                (_future_iso(lease_seconds), utc_now(), job_id, owner),
            )

    def finish_job(
        self,
        job_id: str,
        status: str,
        *,
        error: str | None = None,
        error_kind: str | None = None,
        review_reason: str | None = None,
    ) -> None:
        if status not in {"done", "failed", "review", "cancelled"}:
            raise ValueError(f"invalid final job status: {status}")
        now = utc_now()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE jobs SET status = ?, last_error = ?, last_error_kind = ?, review_reason = ?,
                                lease_owner = NULL, lease_expires_at = NULL, updated_at = ?, completed_at = ?
                WHERE id = ?
                """,
                (status, _short(error), _short(error_kind), _short(review_reason), now, now, job_id),
            )
            if status == "done":
                redacted = canonical_json({"redacted": True})
                conn.execute(
                    "UPDATE jobs SET payload_json = ?, payload_hash = ? WHERE id = ?",
                    (redacted, sha256_text(redacted), job_id),
                )

    def retry_job(
        self,
        job_id: str,
        *,
        error: str,
        error_kind: str,
        delay_seconds: int,
    ) -> None:
        now = utc_now()
        with self.transaction() as conn:
            conn.execute(
                """
                UPDATE jobs SET status = 'retry', lease_owner = NULL, lease_expires_at = NULL,
                                last_error = ?, last_error_kind = ?, available_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (_short(error), _short(error_kind), _future_iso(delay_seconds), now, job_id),
            )

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def queue_counts(self) -> dict[str, int]:
        with self.connect() as conn:
            rows = conn.execute("SELECT status, COUNT(*) AS c FROM jobs GROUP BY status").fetchall()
        return {row["status"]: int(row["c"]) for row in rows}

    def list_jobs(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM jobs WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, min(limit, 500)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (min(limit, 500),)
                ).fetchall()
        return [dict(row) for row in rows]

    # --------------------------------------------------------------------- usage
    def calls_today(self) -> int:
        day = datetime.now(timezone.utc).date().isoformat()
        with self.connect() as conn:
            row = conn.execute("SELECT calls FROM usage WHERE day = ?", (day,)).fetchone()
        return int(row["calls"]) if row else 0

    def record_call(self, input_tokens: int | None = None, output_tokens: int | None = None) -> None:
        day = datetime.now(timezone.utc).date().isoformat()
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO usage(day, calls, input_tokens, output_tokens) VALUES (?, 1, ?, ?)
                ON CONFLICT(day) DO UPDATE SET calls = calls + 1,
                    input_tokens = input_tokens + excluded.input_tokens,
                    output_tokens = output_tokens + excluded.output_tokens
                """,
                (day, int(input_tokens or 0), int(output_tokens or 0)),
            )

    def usage_summary(self) -> dict[str, Any]:
        day = datetime.now(timezone.utc).date().isoformat()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM usage WHERE day = ?", (day,)).fetchone()
        return dict(row) if row else {"day": day, "calls": 0, "input_tokens": 0, "output_tokens": 0}

    # --------------------------------------------------------------------- audit
    def add_audit(
        self,
        event: str,
        *,
        job_id: str | None = None,
        status: str | None = None,
        model: str | None = None,
        returned_model: str | None = None,
        request_id: str | None = None,
        finish_reason: str | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        detail: str | None = None,
    ) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO audit(id, job_id, event, status, model, returned_model, request_id,
                                  finish_reason, input_tokens, output_tokens, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id(),
                    job_id,
                    event,
                    status,
                    model,
                    returned_model,
                    request_id,
                    finish_reason,
                    input_tokens,
                    output_tokens,
                    _short(detail),
                    utc_now(),
                ),
            )

    def last_audit(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit ORDER BY created_at DESC LIMIT ?", (min(limit, 200),)
            ).fetchall()
        return [dict(row) for row in rows]

    # ----------------------------------------------------------------- tombstones
    def is_tombstoned(
        self, scope: str, project_id: str | None, canonical_key: str, statement_hash: str | None = None
    ) -> bool:
        with self.connect() as conn:
            return self.is_tombstoned_conn(conn, scope, project_id, canonical_key, statement_hash)

    def is_tombstoned_conn(
        self,
        conn: sqlite3.Connection,
        scope: str,
        project_id: str | None,
        canonical_key: str,
        statement_hash: str | None = None,
    ) -> bool:
        if scope == "global":
            rows = conn.execute(
                "SELECT statement_hash FROM tombstones WHERE scope = 'global' AND canonical_key = ?",
                (canonical_key,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT statement_hash FROM tombstones
                WHERE scope = 'project' AND project_id = ? AND canonical_key = ?
                """,
                (project_id, canonical_key),
            ).fetchall()
        for row in rows:
            if statement_hash is None or row["statement_hash"] in (None, statement_hash):
                return True
        return False

    # -------------------------------------------------------------------- forget
    def forget(self, memory_id: str, reason: str = "user-forget") -> dict[str, Any]:
        memory = self.get_memory(memory_id)
        if not memory:
            raise StoreError(f"Kayıt bulunamadı: {memory_id}")
        self._forget_many([memory], reason)
        self._post_forget_cleanup()
        return {"forgotten": 1, "id": memory_id, "canonical_key": memory["canonical_key"]}

    def forget_topic(
        self, canonical_key: str, *, scope: str | None = None, project_id: str | None = None, reason: str = "user-forget-topic"
    ) -> dict[str, Any]:
        clauses = ["canonical_key = ?"]
        params: list[Any] = [canonical_key]
        if scope:
            clauses.append("scope = ?")
            params.append(scope)
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id.lower())
        with self.connect() as conn:
            rows = [dict(row) for row in conn.execute(
                f"SELECT * FROM memories WHERE {' AND '.join(clauses)}", params
            ).fetchall()]
        if not rows:
            return {"forgotten": 0, "canonical_key": canonical_key}
        self._forget_many(rows, reason, block_topic=True)
        self._post_forget_cleanup()
        return {"forgotten": len(rows), "canonical_key": canonical_key}

    def _forget_many(self, memories: Sequence[dict[str, Any]], reason: str, *, block_topic: bool = False) -> None:
        texts: set[str] = set()
        evidence_ids: set[str] = set()
        memory_ids: list[str] = []
        scopes: list[tuple[str, str | None]] = []
        with self.transaction() as conn:
            for memory in memories:
                memory_ids.append(memory["id"])
                texts.add(normalize_ws(memory["statement"]))
                texts.add(normalize_ws(memory["title"]))
                scopes.append((memory["scope"], memory.get("project_id")))
                for ev in conn.execute(
                    "SELECT e.id, e.quote FROM memory_evidence me JOIN evidence e ON e.id = me.evidence_id WHERE me.memory_id = ?",
                    (memory["id"],),
                ).fetchall():
                    evidence_ids.add(ev["id"])
                    texts.add(normalize_ws(ev["quote"]))
                conn.execute(
                    "INSERT INTO tombstones(id, scope, project_id, canonical_key, statement_hash, reason, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        new_id(),
                        memory["scope"],
                        memory.get("project_id"),
                        memory["canonical_key"],
                        sha256_text(normalize_ws(memory["statement"])),
                        reason,
                        utc_now(),
                    ),
                )
                conn.execute("DELETE FROM memories WHERE id = ?", (memory["id"],))
            if block_topic:
                seen_keys: set[tuple[str, str | None, str]] = set()
                for memory in memories:
                    key = (memory["scope"], memory.get("project_id"), memory["canonical_key"])
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    conn.execute(
                        "INSERT INTO tombstones(id, scope, project_id, canonical_key, statement_hash, reason, created_at) VALUES (?, ?, ?, ?, NULL, ?, ?)",
                        (new_id(), key[0], key[1], key[2], reason, utc_now()),
                    )
            for scope, project_id in scopes:
                self.bump_epoch(conn, scope, project_id)
            for evidence_id in evidence_ids:
                still = conn.execute(
                    "SELECT 1 FROM memory_evidence WHERE evidence_id = ? LIMIT 1", (evidence_id,)
                ).fetchone()
                if not still:
                    conn.execute("DELETE FROM evidence WHERE id = ?", (evidence_id,))
                else:
                    conn.execute(
                        """
                        UPDATE evidence SET quote = '[forgotten]', quote_hash = ?, source_hash = ?
                        WHERE id = ?
                        """,
                        (sha256_text("[forgotten]"), f"forgotten:{evidence_id}", evidence_id),
                    )
            placeholders = ", ".join("?" for _ in memory_ids)
            conn.execute(f"DELETE FROM context_events WHERE memory_id IN ({placeholders})", memory_ids)
            clean_texts = {text for text in texts if len(text) >= 6}
            self._scrub_jobs(conn, clean_texts)
            for text in clean_texts:
                conn.execute(
                    """
                    UPDATE turns SET user_prompt = REPLACE(user_prompt, ?, '[forgotten]'),
                                     assistant_message = REPLACE(assistant_message, ?, '[forgotten]')
                    WHERE user_prompt LIKE ? OR assistant_message LIKE ?
                    """,
                    (text, text, f"%{text}%", f"%{text}%"),
                )

    def _scrub_jobs(self, conn: sqlite3.Connection, clean_texts: set[str]) -> None:
        if not clean_texts:
            return
        rows = conn.execute("SELECT id, payload_json, status FROM jobs").fetchall()
        for row in rows:
            payload = row["payload_json"]
            changed = False
            for text in clean_texts:
                variants = {text, json.dumps(text, ensure_ascii=False)[1:-1], json.dumps(text)[1:-1]}
                for variant in variants:
                    if variant and variant in payload:
                        payload = payload.replace(variant, "[forgotten]")
                        changed = True
            if not changed:
                continue
            new_status = row["status"]
            if new_status in {"queued", "leased", "retry"}:
                new_status = "cancelled"
            conn.execute(
                "UPDATE jobs SET payload_json = ?, payload_hash = ?, status = ?, review_reason = 'forgotten', updated_at = ?, completed_at = COALESCE(completed_at, ?) WHERE id = ?",
                (payload, sha256_text(payload), new_status, utc_now(), utc_now(), row["id"]),
            )

    def _post_forget_cleanup(self) -> None:
        with self.connect() as conn:
            try:
                conn.execute("INSERT INTO memories_fts(memories_fts) VALUES ('optimize')")
            except sqlite3.DatabaseError:
                pass
            conn.execute("PRAGMA optimize")
        try:
            with self.connect() as conn:
                conn.execute("VACUUM")
        except sqlite3.DatabaseError:
            pass
        self.render_views()

    # --------------------------------------------------------------- context log
    def filter_unseen(
        self, session_id: str, event: str, message_hash: str, rows: Sequence[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        if not rows:
            return []
        with self.connect() as conn:
            seen = conn.execute(
                "SELECT memory_id, revision FROM context_events WHERE session_id = ? AND event = ? AND message_hash = ?",
                (session_id, event, message_hash),
            ).fetchall()
        seen_set = {(row["memory_id"], int(row["revision"])) for row in seen}
        return [row for row in rows if (row["id"], int(row["revision"])) not in seen_set]

    def mark_context(self, session_id: str, event: str, message_hash: str, rows: Sequence[dict[str, Any]]) -> None:
        if not rows:
            return
        now = utc_now()
        with self.transaction() as conn:
            for row in rows:
                conn.execute(
                    "INSERT OR IGNORE INTO context_events(session_id, event, message_hash, memory_id, revision, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (session_id, event, message_hash, row["id"], int(row["revision"]), now),
                )

    # --------------------------------------------------------------------- stats
    def stats(self) -> dict[str, Any]:
        with self.connect() as conn:
            by_status = {
                row["status"]: int(row["c"])
                for row in conn.execute("SELECT status, COUNT(*) c FROM memories GROUP BY status").fetchall()
            }
            by_scope = {
                row["scope"]: int(row["c"])
                for row in conn.execute("SELECT scope, COUNT(*) c FROM memories GROUP BY scope").fetchall()
            }
            projects = int(conn.execute("SELECT COUNT(*) c FROM projects").fetchone()["c"])
            evidence = int(conn.execute("SELECT COUNT(*) c FROM evidence").fetchone()["c"])
            tombstones = int(conn.execute("SELECT COUNT(*) c FROM tombstones").fetchone()["c"])
        return {
            "memories": by_status,
            "scope": by_scope,
            "projects": projects,
            "evidence": evidence,
            "tombstones": tombstones,
            "queue": self.queue_counts(),
            "usage": self.usage_summary(),
        }

    def integrity(self) -> dict[str, Any]:
        with self.connect() as conn:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            foreign = conn.execute("PRAGMA foreign_key_check").fetchall()
        return {"integrity": integrity, "foreign_key_violations": len(foreign)}

    # --------------------------------------------------------------------- views
    def render_views(self) -> dict[str, Any]:
        """Regenerate local views and mirror approved records into the vault."""
        views_dir = self.path.parent / "views"
        internal = {"status": "skipped", "written": 0}
        projects: list[dict[str, Any]] = []
        try:
            views_dir.mkdir(parents=True, exist_ok=True)
            with self.connect() as conn:
                projects = [dict(row) for row in conn.execute("SELECT * FROM projects ORDER BY display_name").fetchall()]
            written = 0
            self._write_view(views_dir / "global.md", self._view_for("global", None, "Global"))
            written += 1
            for project in projects:
                self._write_view(
                    views_dir / f"project-{project['id']}.md",
                    self._view_for("project", project["id"], project["display_name"]),
                )
                written += 1
            self._write_view(views_dir / "candidates.md", self._view_candidates())
            written += 1
            internal = {"status": "ok", "written": written}
        except OSError:
            pass

        vault_result: dict[str, Any] = {"status": "disabled"}
        if self.vault is not None:
            try:
                # Serialize publishers so an older snapshot cannot restore a forgotten note.
                with self.transaction() as conn:
                    vault_result = self._publish_vault(conn, self.vault)
            except (OSError, VaultError) as exc:
                vault_result = {"status": "error", "error": type(exc).__name__}
        return {"internal": internal, "vault": vault_result}

    def _publish_vault(self, conn: sqlite3.Connection, target: VaultTarget) -> dict[str, object]:
        projects = conn.execute("SELECT id, display_name FROM projects").fetchall()
        name_counts = Counter(p["display_name"].casefold() for p in projects)
        statements: dict[str | None, list[str]] = {}
        for row in conn.execute("""
            SELECT project_id, scope, title, statement FROM memories WHERE status = 'active'
            ORDER BY pinned DESC, updated_at DESC, id
        """):
            if contains_secret(row["title"]) or contains_secret(row["statement"]):
                continue
            project_id = None if row["scope"] == "global" else row["project_id"]
            statements.setdefault(project_id, []).append("- " + normalize_ws(row["statement"]))

        files: dict[PurePosixPath, str] = {}
        labels: dict[PurePosixPath, str] = {}
        if target.global_scope_enabled:
            body = "\n".join(statements.get(None, ["Henüz genel tercih kaydedilmedi."]))
            files[GLOBAL_NOTE_PATH] = managed_markdown("# Genel tercihler\n\n" + body, kind="view", scope="global")
        for project in projects:
            project_id, name = project["id"], project["display_name"]
            if project_id.lower() not in target.allowed_projects:
                continue
            unique = name_counts[name.casefold()] == 1
            path = project_note_path(name, project_id, unique_name=unique)
            label = normalize_ws(name)
            labels[path] = label if unique else f"{label} ({project_id[:8]})"
            if project_id not in statements:
                continue
            body = f"# {label} — Öğrenilenler\n\n" + "\n".join(statements[project_id])
            files[path] = managed_markdown(body, kind="view", scope="project", project_id=project_id, project_name=name)
        return sync_managed_views(target, files, labels=labels)

    def _view_for(self, scope: str, project_id: str | None, title: str) -> str:
        rows = [
            row
            for row in self.list_memories(scope=scope, project_id=project_id, status="active", limit=5000)
            if not contains_secret(row.get("title", "")) and not contains_secret(row.get("statement", ""))
        ]
        lines = [
            f"# Agent Memory — {title}",
            "",
            "> Generated from `memory.sqlite3`. Do not edit this file; edit the database through the CLI.",
            "",
        ]
        if not rows:
            lines.append("_No active records._")
        by_kind: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            by_kind.setdefault(row["kind"], []).append(row)
        for kind in ("preference", "decision", "fact", "procedure", "pitfall"):
            if kind not in by_kind:
                continue
            lines.append(f"## {kind.capitalize()}")
            lines.append("")
            for row in by_kind[kind]:
                pin = "📌 " if row["pinned"] else ""
                lines.append(f"- {pin}**{row['title']}** (`{row['id']}`, rev {row['revision']}) — {row['statement']}")
            lines.append("")
        return "\n".join(lines)

    def _view_candidates(self) -> str:
        rows = self.list_memories(status="candidate", limit=5000) + self.list_memories(status="conflicted", limit=5000)
        lines = [
            "# Agent Memory — Candidates and Conflicts",
            "",
            "> Generated from `memory.sqlite3`. These records are not injected into Codex context.",
            "",
        ]
        if not rows:
            lines.append("_No candidates or conflicts._")
        for row in rows:
            lines.append(
                f"- **[{row['status']}] {row['title']}** (`{row['id']}`) — {row['statement']}"
            )
        return "\n".join(lines)

    def _write_view(self, path: Path, text: str) -> None:
        import tempfile

        fd, tmp_name = tempfile.mkstemp(prefix=".view-", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text + "\n")
            os.replace(tmp_name, path)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

    # --------------------------------------------------------------------- tidy
    def tidy(
        self,
        apply: bool = False,
        *,
        candidate_retention_days: int = 30,
        job_retention_days: int = 7,
        failed_job_retention_days: int = 7,
        turn_retention_days: int = 7,
    ) -> dict[str, Any]:
        now = utc_now()
        actions: dict[str, int] = {
            "duplicates": 0,
            "expired": 0,
            "stale_candidates": 0,
            "orphan_evidence": 0,
            "expired_jobs": 0,
            "expired_turns": 0,
        }
        with self.connect() as conn:
            rows = [dict(row) for row in conn.execute(
                "SELECT * FROM memories WHERE status = 'active' ORDER BY scope, project_id, canonical_key, pinned DESC, updated_at DESC"
            ).fetchall()]
        groups: dict[tuple[str, str | None, str], list[dict[str, Any]]] = {}
        for row in rows:
            groups.setdefault((row["scope"], row["project_id"], row["canonical_key"]), []).append(row)
        duplicate_ids: list[str] = []
        for group in groups.values():
            if len(group) < 2:
                continue
            keep = group[0]
            for row in group[1:]:
                if row.get("pinned"):
                    continue
                if normalize_ws(row["statement"]) == normalize_ws(keep["statement"]):
                    duplicate_ids.append(row["id"])
        expired_ids: list[str] = []
        stale_candidates: list[str] = []
        cutoff = _days_ago(candidate_retention_days)
        with self.connect() as conn:
            expired_ids = [
                row["id"]
                for row in conn.execute(
                    "SELECT id FROM memories WHERE status = 'active' AND pinned = 0 AND expires_at IS NOT NULL AND expires_at < ?",
                    (now,),
                ).fetchall()
            ]
            stale_candidates = [
                row["id"]
                for row in conn.execute(
                    "SELECT id FROM memories WHERE status = 'candidate' AND updated_at < ?", (cutoff,)
                ).fetchall()
            ]
        actions["duplicates"] = len(duplicate_ids)
        actions["expired"] = len(expired_ids)
        actions["stale_candidates"] = len(stale_candidates)
        if apply:
            with self.transaction() as conn:
                for memory_id in duplicate_ids:
                    conn.execute(
                        "UPDATE memories SET status = 'superseded', updated_at = ? WHERE id = ?",
                        (now, memory_id),
                    )
                for memory_id in expired_ids:
                    conn.execute(
                        "UPDATE memories SET status = 'superseded', updated_at = ? WHERE id = ?",
                        (now, memory_id),
                    )
                for memory_id in stale_candidates:
                    conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
                before = conn.execute("SELECT COUNT(*) c FROM evidence").fetchone()["c"]
                conn.execute(
                    """
                    DELETE FROM evidence
                    WHERE captured_at < ? AND id NOT IN (SELECT evidence_id FROM memory_evidence)
                    """,
                    (_days_ago(7),),
                )
                after = conn.execute("SELECT COUNT(*) c FROM evidence").fetchone()["c"]
                actions["orphan_evidence"] = int(before) - int(after)
                jobs_before = int(conn.execute("SELECT COUNT(*) c FROM jobs").fetchone()["c"])
                turns_before = int(conn.execute("SELECT COUNT(*) c FROM turns").fetchone()["c"])
                conn.execute(
                    "DELETE FROM jobs WHERE status = 'done' AND completed_at < ?",
                    (_days_ago(job_retention_days),),
                )
                conn.execute(
                    "DELETE FROM jobs WHERE status IN ('failed', 'review', 'cancelled') AND completed_at < ?",
                    (_days_ago(failed_job_retention_days),),
                )
                turn_cutoff = _days_ago(turn_retention_days)
                conn.execute(
                    """
                    DELETE FROM turns
                    WHERE updated_at < ? AND (job_id IS NULL OR job_id NOT IN
                        (SELECT id FROM jobs WHERE status IN ('queued', 'leased', 'retry')))
                    """,
                    (turn_cutoff,),
                )
                conn.execute("DELETE FROM checkpoints WHERE created_at < ?", (turn_cutoff,))
                jobs_after = int(conn.execute("SELECT COUNT(*) c FROM jobs").fetchone()["c"])
                turns_after = int(conn.execute("SELECT COUNT(*) c FROM turns").fetchone()["c"])
                actions["expired_jobs"] = jobs_before - jobs_after
                actions["expired_turns"] = turns_before - turns_after
            self._post_forget_cleanup()
        return actions

    # -------------------------------------------------------------- export/import
    def export_data(
        self,
        *,
        scope: str = "all",
        project_id: str | None = None,
        include_candidates: bool = True,
    ) -> dict[str, Any]:
        statuses = ["active", "candidate", "conflicted"] if include_candidates else ["active"]
        placeholders = ", ".join("?" for _ in statuses)
        clauses = [f"status IN ({placeholders})"]
        params: list[Any] = list(statuses)
        if scope == "global":
            clauses.append("scope = 'global'")
        elif scope == "project" and project_id:
            clauses.append("scope = 'project' AND project_id = ?")
            params.append(project_id.lower())
        with self.connect() as conn:
            memories = [dict(row) for row in conn.execute(
                f"SELECT * FROM memories WHERE {' AND '.join(clauses)}", params
            ).fetchall()]
            data = []
            for memory in memories:
                evidence = [dict(row) for row in conn.execute(
                    """
                    SELECT e.source_role, e.source_event, e.quote, e.captured_at, e.redaction_count
                    FROM memory_evidence me JOIN evidence e ON e.id = me.evidence_id
                    WHERE me.memory_id = ? ORDER BY e.captured_at
                    """,
                    (memory["id"],),
                ).fetchall()]
                item = {
                    key: memory[key]
                    for key in (
                        "id", "canonical_key", "scope", "project_id", "title", "statement", "kind", "status",
                        "origin", "branch", "path_glob", "pinned", "revision", "source_order", "source_at",
                        "created_at", "updated_at", "expires_at", "extractor_version", "prompt_version",
                        "requested_model", "returned_model",
                    )
                }
                item["evidence"] = evidence
                item["project_key"] = None
                if memory["project_id"]:
                    project = self.find_project_by_id(memory["project_id"])
                    item["project_key"] = project["canonical_key"] if project else None
                data.append(item)
        return {
            "tool": "codex-agent-memory",
            "export_version": 1,
            "exported_at": utc_now(),
            "memories": data,
        }

    def import_data(
        self,
        payload: dict[str, Any],
        *,
        dry_run: bool = True,
        project_map: dict[str, str] | None = None,
        activate: bool = False,
    ) -> dict[str, Any]:
        if payload.get("export_version") != 1 or not isinstance(payload.get("memories"), list):
            raise StoreError("Desteklenmeyen dışa aktarma biçimi")
        project_map = project_map or {}
        planned = 0
        skipped = 0
        for item in payload["memories"]:
            if item.get("scope") == "project":
                key = item.get("project_key")
                if key not in project_map:
                    skipped += 1
                    continue
            planned += 1
        if dry_run:
            return {"dry_run": True, "planned": planned, "skipped": skipped}
        imported = 0
        invalid = 0
        for item in payload["memories"]:
            if not isinstance(item, dict) or not all(key in item for key in ("canonical_key", "title", "statement", "kind", "scope")):
                invalid += 1
                continue
            title = normalize_ws(str(item.get("title", "")))
            statement = normalize_ws(str(item.get("statement", "")))
            if not 1 <= len(title) <= 120 or not 1 <= len(statement) <= 400:
                invalid += 1
                continue
            if item.get("kind") not in {"preference", "decision", "fact", "procedure", "pitfall"}:
                invalid += 1
                continue
            if item.get("scope") not in {"global", "project"}:
                invalid += 1
                continue
            if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{1,79}", str(item.get("canonical_key", ""))):
                invalid += 1
                continue
            if contains_secret(title) or contains_secret(statement):
                invalid += 1
                continue
            project_id = None
            if item.get("scope") == "project":
                project_id = project_map.get(item.get("project_key"))
                if not project_id:
                    skipped += 1
                    continue
            canonical = item.get("canonical_key")
            if self.is_tombstoned(item.get("scope"), project_id, canonical, sha256_text(normalize_ws(item.get("statement", "")))):
                skipped += 1
                continue
            with self.transaction() as conn:
                record = dict(item)
                record["id"] = new_id()
                record["project_id"] = project_id
                record["status"] = "active" if activate and item.get("status") == "active" else "candidate"
                record["title"] = title
                record["statement"] = statement
                record["source_order"] = item.get("source_order") or utc_now()
                record["supersedes_id"] = None
                record.pop("evidence", None)
                record.pop("project_key", None)
                memory_id = self.insert_memory(conn, record)
                for ev in item.get("evidence", []) or []:
                    if not isinstance(ev, dict) or not ev.get("quote"):
                        continue
                    quote = normalize_ws(str(ev["quote"]))
                    masked = mask_text(quote)
                    quote = masked.text
                    redaction_count = int(ev.get("redaction_count") or 0) + masked.redactions
                    role = str(ev.get("source_role") or "system")
                    if role not in {"user", "assistant", "tool", "repo", "web", "system", "cli"}:
                        role = "system"
                    source_hash = sha256_text(f"import|{project_id or 'global'}|{role}|{quote}")
                    quote_hash = sha256_text(quote)
                    evidence_id = new_id()
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO evidence(id, project_id, session_id, turn_id, source_role, source_event,
                                                       source_hash, quote, quote_hash, captured_at, redaction_count)
                        VALUES (?, ?, 'import', NULL, ?, 'import', ?, ?, ?, ?, ?)
                        """,
                        (
                            evidence_id,
                            project_id,
                            role,
                            source_hash,
                            quote,
                            quote_hash,
                            ev.get("captured_at") or utc_now(),
                            redaction_count,
                        ),
                    )
                    row = conn.execute(
                        "SELECT id FROM evidence WHERE source_hash = ? AND quote_hash = ? AND source_role = ?",
                        (source_hash, quote_hash, role),
                    ).fetchone()
                    if row:
                        self.link_evidence(conn, memory_id, row["id"])
            imported += 1
        self.render_views()
        return {"dry_run": False, "imported": imported, "skipped": skipped, "invalid": invalid}


def _short(value: str | None, limit: int = 500) -> str | None:
    if value is None:
        return None
    return str(value)[:limit]


def _future_iso(seconds: int) -> str:
    from datetime import timedelta

    return (datetime.now(timezone.utc) + timedelta(seconds=max(1, seconds))).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def _days_ago(days: int) -> str:
    from datetime import timedelta

    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def _fts_tokens(query: str) -> list[str]:
    tokens = re.findall(r"[\w\u00c0-\u024f\u1e00-\u1eff]{2,}", query or "", flags=re.UNICODE)
    seen: set[str] = set()
    result: list[str] = []
    for token in tokens:
        lowered = token.casefold()
        if lowered in seen or lowered in {"the", "and", "for", "with", "bir", "ile", "için", "ve"}:
            continue
        seen.add(lowered)
        result.append(token)
    return result[:12]

