#!/usr/bin/env python3
"""Retire explicitly selected missing projects or an unused local demo record."""

from __future__ import annotations

import argparse
import datetime as dt
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import tempfile
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from agent_memory.config import ConfigError, PROJECT_ID_RE, SCHEMA_VERSION, default_config_path, load_config

GENERATED = b"> Generated from `memory.sqlite3`."
PROJECT_TABLES = ("memories", "evidence", "tombstones", "jobs", "sessions", "turns", "checkpoints")
ACTIVE_JOBS = ("queued", "leased", "retry", "review")


class Refused(RuntimeError):
    pass


def normalized(path: Path | str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def exists(path: Path) -> bool:
    """A dangling symlink or inaccessible path must never count as missing."""
    try:
        path.lstat()
        return True
    except (FileNotFoundError, NotADirectoryError):
        return False


def identity_path(value: str) -> Path:
    prefix, sep, raw = value.partition(":")
    if not sep or prefix not in ("path", "git") or not Path(raw).is_absolute():
        raise Refused("unknown or nonabsolute project identity")
    return Path(raw)


def expected_root(config, coding_root: Path, name: str) -> Path:
    return coding_root / name if name != "demo-project" else config.data_dir / "demo-project"


def candidates_for(conn, name: str, root: Path):
    expected = normalized(root)
    matches = []
    for row in conn.execute("SELECT * FROM projects WHERE display_name=?", (name,)):
        aliases = [
            key[0] for key in conn.execute("SELECT alias_key FROM project_aliases WHERE project_id=?", (row["id"],))
        ]
        # A matching display name in a different directory is not a target.
        keys = [row["canonical_key"], *aliases]
        expected_keys = {f"path:{expected}", f"git:{normalized(root / '.git')}"}
        if (row["root_hint"] and normalized(row["root_hint"]) == expected) or expected_keys.intersection(keys):
            matches.append((dict(row), aliases))
    return matches


def count(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()[0]


def recent_or_unknown(raw: str | None, cutoff: dt.datetime) -> bool:
    if not raw:
        return True
    try:
        stamp = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return stamp.tzinfo is None or stamp >= cutoff
    except ValueError:
        return True


def find_shared_refs(conn, pid: str) -> int:
    return sum(count(conn, sql, (pid, pid)) for sql in (
        "SELECT COUNT(*) FROM memories WHERE supersedes_id IN (SELECT id FROM memories WHERE project_id=?) "
        "AND (project_id IS NULL OR project_id<>?)",
        "SELECT COUNT(*) FROM turns WHERE job_id IN (SELECT id FROM jobs WHERE project_id=?) "
        "AND (project_id IS NULL OR project_id<>?)",
        *(
            f"SELECT COUNT(*) FROM {table} WHERE session_id IN (SELECT id FROM sessions WHERE project_id=?) "
            "AND (project_id IS NULL OR project_id<>?)"
            for table in ("turns", "jobs", "checkpoints")
        ),
    ))


def inspect_target(conn, config, coding_root: Path, name: str, cutoff: dt.datetime) -> dict:
    root = expected_root(config, coding_root, name)
    matches = candidates_for(conn, name, root)
    if not matches:
        return {"project": name, "status": "absent"}
    if len(matches) != 1:
        return {"project": name, "status": "blocked", "reason": "ambiguous matching identities"}
    project, aliases = matches[0]
    pid = project["id"]
    info = {"project": name, "id": pid, "status": "eligible", "allowed": config.project_allowed(pid)}
    if not PROJECT_ID_RE.fullmatch(pid):
        return {**info, "status": "blocked", "reason": "invalid project ID"}

    def block(reason):
        return {**info, "status": "blocked", "reason": reason}

    try:
        paths = [root, identity_path(project["canonical_key"]), *(identity_path(key) for key in aliases)]
        if project["root_hint"]:
            hint = Path(project["root_hint"])
            if not hint.is_absolute():
                raise Refused("nonabsolute project root hint")
            paths.append(hint)
        # Git common-dir and all aliases are evidence that a checkout may still
        # exist, even if the original worktree's root is gone.
        if name != "demo-project" and any(exists(path) for path in paths):
            return block("existing project root, alias, or Git common directory")
        if name == "demo-project":
            if project["canonical_key"] != f"path:{normalized(root)}" or any(
                normalized(path) != normalized(root) for path in paths
            ):
                return block("demo identity or aliases point elsewhere")
            if root.is_symlink():
                return block("demo directory is a symlink")
            if exists(root):
                if not root.is_dir():
                    return block("demo path is not a directory")
                entries = list(root.iterdir())
                if any(
                    item.name != "README.md" or item.is_symlink() or not item.is_file() for item in entries
                ):
                    return block("demo directory is not the original empty demo")
    except (OSError, Refused) as exc:
        return block(f"project path cannot be verified: {type(exc).__name__}")

    totals = {table: count(conn, f"SELECT COUNT(*) FROM {table} WHERE project_id=?", (pid,))
              for table in PROJECT_TABLES}
    totals["aliases"] = len(aliases)
    totals["scope_epochs"] = count(conn, "SELECT COUNT(*) FROM scope_epochs WHERE scope_key=?", (f"project:{pid}",))
    totals["audit"] = count(conn, "SELECT COUNT(*) FROM audit WHERE job_id IN (SELECT id FROM jobs WHERE project_id=?)", (pid,))
    totals["revisions"] = count(conn, "SELECT COUNT(*) FROM revisions WHERE memory_id IN (SELECT id FROM memories WHERE project_id=?)", (pid,))
    totals["context_events"] = count(conn, "SELECT COUNT(*) FROM context_events WHERE memory_id IN (SELECT id FROM memories WHERE project_id=?) OR session_id IN (SELECT id FROM sessions WHERE project_id=?)", (pid, pid))
    totals["memory_evidence"] = count(conn, "SELECT COUNT(*) FROM memory_evidence WHERE memory_id IN (SELECT id FROM memories WHERE project_id=?)", (pid,))
    shared = count(conn, """
        SELECT COUNT(DISTINCT e.id) FROM evidence e
        JOIN memory_evidence me ON me.evidence_id=e.id JOIN memories m ON m.id=me.memory_id
        WHERE e.project_id=? AND (m.project_id IS NULL OR m.project_id<>?)
    """, (pid, pid))
    info["counts"] = totals
    info["preserved_shared_evidence"] = shared
    info["candidate_records"] = count(conn, "SELECT COUNT(*) FROM memories WHERE project_id=? AND status IN ('candidate','conflicted')", (pid,))
    if find_shared_refs(conn, pid):
        return block("another project or global record directly references a target memory, job or session")
    if count(conn, "SELECT COUNT(*) FROM jobs WHERE project_id=? AND status IN (?,?,?,?)", (pid, *ACTIVE_JOBS)):
        return block("pending or active jobs")
    if name == "demo-project" and any(totals[table] for table in PROJECT_TABLES):
        return block("demo contains memory or session history")
    if name != "demo-project":
        # Unclosed historical sessions are common; only protect current or
        # unparseable in-flight activity, rather than deleting it blindly.
        timestamps = conn.execute("""
            SELECT last_seen_at FROM sessions WHERE project_id=? AND ended_at IS NULL
            UNION ALL SELECT updated_at FROM turns WHERE project_id=? AND status='open'
        """, (pid, pid))
        if any(recent_or_unknown(row[0], cutoff) for row in timestamps):
            return block("recent or unverified open session/turn activity")
    return info


def connect(db: Path, *, write: bool = False):
    if db.is_symlink() or not db.is_file():
        raise Refused("database must be an existing regular local file")
    conn = sqlite3.connect(db.as_uri() + ("?mode=rw" if write else "?mode=ro"),
                           uri=True, isolation_level=None, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    if write:
        conn.execute("PRAGMA secure_delete=ON")
    return conn


def verify_database(conn):
    version = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    if not version or version[0] != str(SCHEMA_VERSION):
        raise Refused("unsupported Agent Memory database schema")
    if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok" or list(conn.execute("PRAGMA foreign_key_check")):
        raise Refused("database integrity or foreign keys are not clean")


def update_allowlist(original: bytes, ids: set[str]) -> bytes:
    text = original.decode("utf-8")
    expected = tomllib.loads(text)
    old = expected.get("projects", {}).get("allow", [])
    remaining = [item for item in old if item.lower() not in ids]
    if old == remaining:
        return original
    expected["projects"]["allow"] = remaining
    section = re.search(r"(?ms)^\s*\[projects\][^\n]*\n(.*?)(?=^\s*\[|\Z)", text)
    if not section:
        raise Refused("cannot safely locate projects.allow in the TOML file")
    body = section.group(1)
    updated, n = re.subn(r"(?ms)(^[ \t]*allow[ \t]*=[ \t]*)\[[^\]]*\]",
                         lambda m: m.group(1) + json.dumps(remaining), body)
    if n != 1:
        raise Refused("cannot safely edit projects.allow")
    result = text[:section.start(1)] + updated + text[section.end(1):]
    if tomllib.loads(result) != expected:
        raise Refused("allowlist edit would change other configuration values")
    return result.encode("utf-8")


def candidate_view(conn) -> bytes:
    rows = []
    for status in ("candidate", "conflicted"):
        rows.extend(conn.execute("""
            SELECT status,title,id,statement FROM memories WHERE status=?
            ORDER BY pinned DESC, updated_at DESC LIMIT 5000
        """, (status,)))
    lines = ["# Agent Memory — Candidates and Conflicts", "",
             "> Generated from `memory.sqlite3`. These records are not injected into Codex context.", ""]
    if not rows:
        lines.append("_No candidates or conflicts._")
    for row in rows:
        lines.append(f"- **[{row['status']}] {row['title']}** (`{row['id']}`) — {row['statement']}")
    return ("\n".join(lines) + "\n").encode()


def regular_bytes(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise Refused(f"{path.name} is not a regular managed file")
    return path.read_bytes()


def target_views(config, plan, conn):
    files = {}
    for item in plan:
        path = config.views_dir / f"project-{item['id']}.md"
        if exists(path):
            value = regular_bytes(path)
            if GENERATED not in value or not value.startswith(b"# Agent Memory"):
                raise Refused(f"{path.name} is not a generated view")
            files[path] = (value, None)
    path = config.views_dir / "candidates.md"
    if any(item["candidate_records"] for item in plan) and exists(path):
        value = regular_bytes(path)
        if value != candidate_view(conn):
            raise Refused("candidate view is not synchronized; do not overwrite other records")
        files[path] = (value, None)  # regenerated from the same write transaction
    return files


def atomic_replace(path: Path, contents: bytes, mode: int):
    fd, temp = tempfile.mkstemp(prefix=".retire-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), mode)
            f.write(contents)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def backup_files(config, plan, files):
    if config.backups_dir.is_symlink():
        raise Refused("backup directory is a symlink")
    config.backups_dir.mkdir(mode=0o700, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="retire-projects-", dir=config.backups_dir))
    for path, (original, _replacement) in files.items():
        destination = backup / path.name
        destination.write_bytes(original)
        destination.chmod(0o600)
    database = backup / "memory.sqlite3"
    database.touch(mode=0o600, exist_ok=False)
    with closing(connect(config.db_path)) as source, closing(sqlite3.connect(database)) as destination:
        source.backup(destination)
        if destination.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or list(destination.execute("PRAGMA foreign_key_check")):
            raise Refused("SQLite backup failed integrity check")
    manifest = {"targets": plan, "state": "prepared", "config": config.path.name}
    (backup / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    (backup / "manifest.json").chmod(0o600)
    return backup


def delete_project(conn, pid):
    # Foreign keys clean up memory_evidence and revisions when deleting a memory.
    conn.execute("DELETE FROM context_events WHERE memory_id IN (SELECT id FROM memories WHERE project_id=?) OR session_id IN (SELECT id FROM sessions WHERE project_id=?)", (pid, pid))
    conn.execute("DELETE FROM audit WHERE job_id IN (SELECT id FROM jobs WHERE project_id=?)", (pid,))
    for table in ("turns", "checkpoints", "jobs", "sessions", "memories"):
        conn.execute(f"DELETE FROM {table} WHERE project_id=?", (pid,))
    # Evidence used by a global or other-project memory retains its full
    # historical provenance. No unrelated evidence row or link is modified.
    conn.execute("""
        DELETE FROM evidence WHERE project_id=?
        AND NOT EXISTS (SELECT 1 FROM memory_evidence WHERE evidence_id=evidence.id)
    """, (pid,))
    conn.execute("DELETE FROM tombstones WHERE project_id=? AND scope='project'", (pid,))
    conn.execute("DELETE FROM scope_epochs WHERE scope_key=?", (f"project:{pid}",))
    conn.execute("DELETE FROM projects WHERE id=?", (pid,))


def apply_plan(conn, config, plan, original, coding_root, cutoff):
    eligible = [item for item in plan if item["status"] == "eligible"]
    if any(item["status"] == "blocked" for item in plan):
        raise Refused("at least one requested target is blocked; nothing was removed")
    if not eligible:
        return None
    if config.vault_enabled:
        raise Refused("external vault enabled; only local retirement is supported")
    if config.views_dir.is_symlink():
        raise Refused("views directory is a symlink")
    if regular_bytes(config.path) != original:
        raise Refused("config changed during retirement planning")
    ids = {item["id"].lower() for item in eligible}
    replacement = update_allowlist(original, ids)
    files = target_views(config, eligible, conn)
    target_candidate_ids = [
        row[0] for item in eligible for row in conn.execute(
            "SELECT id FROM memories WHERE project_id=? AND status IN ('candidate','conflicted')",
            (item["id"],),
        )
    ]
    files[config.path] = (original, replacement)
    modes = {path: stat.S_IMODE(path.stat().st_mode) for path in files}
    backup = backup_files(config, eligible, files)
    # The backup can take long enough for a previously absent checkout to return.
    if any(inspect_target(conn, config, coding_root, item["project"], cutoff) != item
           for item in eligible):
        raise Refused("retirement targets changed while preparing the backup")
    applied = []
    try:
        for item in eligible:
            delete_project(conn, item["id"])
        if list(conn.execute("PRAGMA foreign_key_check")):
            raise Refused("retirement would leave invalid foreign-key references")
        candidates = config.views_dir / "candidates.md"
        if candidates in files:
            files[candidates] = (files[candidates][0], candidate_view(conn))
        for path, (before, after) in files.items():
            if regular_bytes(path) != before:
                raise Refused(f"{path.name} changed while planning the retirement")
            if after == before:
                continue
            if after is None:
                path.unlink()
            else:
                atomic_replace(path, after, modes[path])
            applied.append(path)
        conn.commit()
    except Exception:
        conn.rollback()
        for path in reversed(applied):
            before, after = files[path]
            if (after is None and not exists(path)) or (after is not None and exists(path) and regular_bytes(path) == after):
                atomic_replace(path, before, modes[path])
        raise
    manifest_path = backup / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["state"] = "committed"
    atomic_replace(manifest_path, (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode(), 0o600)
    # A concurrent stale render/settings write can happen after SQLite commits.
    # Report the incomplete output, without overwriting that separate writer.
    live_config = tomllib.loads(regular_bytes(config.path).decode("utf-8"))
    if ids.intersection(item.lower() for item in live_config.get("projects", {}).get("allow", [])):
        raise Refused(f"retirement committed, but its allowlist was changed concurrently; backup: {backup}")
    for item in eligible:
        if count(conn, "SELECT COUNT(*) FROM projects WHERE id=?", (item["id"],)):
            raise Refused(f"retirement committed, but a project was re-created concurrently; backup: {backup}")
        path = config.views_dir / f"project-{item['id']}.md"
        if exists(path):
            raise Refused(f"retirement committed, but a target view was re-created concurrently; backup: {backup}")
    candidates = config.views_dir / "candidates.md"
    if target_candidate_ids and exists(candidates):
        contents = regular_bytes(candidates)
        if any(f"(`{memory_id}`) — ".encode() in contents for memory_id in target_candidate_ids):
            raise Refused(f"retirement committed, but its candidate view was re-created concurrently; backup: {backup}")
    return backup


def run(config_path, coding_root, targets=(), *, apply=False):
    if (not isinstance(targets, (tuple, list)) or not targets or
            any(not isinstance(name, str) or not name.isprintable() or not name.strip()
                or name.startswith(".") or Path(name).name != name or "\\" in name
                for name in targets) or len(set(targets)) != len(targets)):
        raise Refused("explicit, unique project directory names are required")
    config_path = Path(config_path or default_config_path()).expanduser().absolute()
    original = regular_bytes(config_path)
    config = load_config(config_path)
    if not config.exists or regular_bytes(config_path) != original:
        raise Refused("Agent Memory config changed while loading")
    coding_root = Path(coding_root).expanduser()
    if not coding_root.is_dir() or coding_root.is_symlink() or coding_root.resolve() == Path("/"):
        raise Refused("Coding root is not accessible; refusing to treat paths as missing")
    coding_root = coding_root.resolve()
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
    conn = connect(config.db_path, write=apply)
    try:
        conn.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        verify_database(conn)
        plan = [inspect_target(conn, config, coding_root, name, cutoff) for name in targets]
        if not apply:
            return {"mode": "dry-run", "targets": plan}
        backup = apply_plan(conn, config, plan, original, coding_root, cutoff)
        return {"mode": "apply", "targets": plan, "backup": str(backup) if backup else None}
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--coding-root", type=Path, required=True)
    parser.add_argument("--target", required=True, action="append")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        result = run(args.config, args.coding_root, args.target, apply=args.apply)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, sqlite3.Error, ValueError, ConfigError, Refused) as exc:
        print(f"Retirement refused: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
