from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from agent_memory.config import Config, write_config
from agent_memory.identity import resolve_project
from agent_memory.store import Store, StoreError

spec = importlib.util.spec_from_file_location("retire_missing_projects", ROOT / "install" / "retire-missing-projects.py")
retire = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retire)

OLD = "2025-01-01T00:00:00.000Z"


class RetirementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.coding = self.home / "Coding"
        self.coding.mkdir()
        self.data = self.home / "agent-memory"
        self.data.mkdir()
        self.demo = self.data / "demo-project"
        self.demo.mkdir()
        (self.demo / "README.md").write_text("Existing local demo marker.\n")
        self.other = self.coding / "other"
        self.other.mkdir()
        self.store = Store(self.data / "memory.sqlite3")
        self.store.init()
        self.sample = self.store.get_or_create_project("path:" + str(self.coding / "sample"), "sample", str(self.coding / "sample"))
        self.demo_id = self.store.get_or_create_project("path:" + str(self.demo), "demo-project", str(self.demo))
        self.other_id = self.store.get_or_create_project("path:" + str(self.other), "other", str(self.other))
        self.config = Config(path=self.data / "config.toml", exists=True, data_dir=self.data,
                             allow_projects=(self.sample, self.other_id), mode="active")
        write_config(self.config)
        with self.config.path.open("a") as handle:
            handle.write("\n# Unrelated user comment.\n")
        self.setup_records()
        self.store.render_views()

    def add_memory(self, conn, ident, pid, status):
        conn.execute("""
            INSERT INTO memories(id,canonical_key,scope,project_id,title,statement,kind,status,origin,source_order,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        """, (ident, ident, "project" if pid else "global", pid, ident, "Fixture statement: " + ident,
              "fact", status, "verified", OLD, OLD, OLD))

    def add_evidence(self, conn, ident, pid):
        conn.execute("""
            INSERT INTO evidence(id,project_id,source_role,source_event,source_hash,quote,quote_hash,captured_at)
            VALUES(?,?,?,?,?,?,?,?)
        """, (ident, pid, "user", "fixture", "src:" + ident, "Fixture quotation: " + ident, "quote:" + ident, OLD))

    def setup_records(self):
        with self.store.transaction() as conn:
            self.add_memory(conn, "sample-active", self.sample, "active")
            self.add_memory(conn, "sample-candidate", self.sample, "candidate")
            self.add_memory(conn, "global-memory", None, "active")
            self.add_memory(conn, "outside-candidate", self.other_id, "candidate")
            for ident, pid in (("target-evidence", self.sample), ("shared-evidence", self.sample), ("outside-evidence", None)):
                self.add_evidence(conn, ident, pid)
            conn.executemany("INSERT INTO memory_evidence VALUES(?,?)", [
                ("sample-active", "target-evidence"), ("sample-active", "shared-evidence"),
                ("global-memory", "shared-evidence"), ("sample-active", "outside-evidence"),
            ])
            conn.execute("INSERT INTO revisions VALUES(?,?,?,?,?,?)",
                         ("revision-sample", "sample-active", 1, "{}", "fixture", OLD))
            conn.execute("INSERT INTO revisions VALUES(?,?,?,?,?,?)",
                         ("revision-global", "global-memory", 1, "{}", "fixture", OLD))
            conn.execute("INSERT INTO scope_epochs VALUES(?,?,?,?)", ("project:" + self.sample, 0, 0, OLD))
            conn.execute("INSERT INTO scope_epochs VALUES(?,?,?,?)", ("global", 7, 0, OLD))
            conn.execute("INSERT INTO sessions(id,project_id,cwd,last_seen_at) VALUES(?,?,?,?)",
                         ("sample-session", self.sample, str(self.coding / "sample"), OLD))
            conn.execute("INSERT INTO turns(id,session_id,turn_id,project_id,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                         ("sample-turn", "sample-session", "old-turn", self.sample, "open", OLD, OLD))
            conn.execute("INSERT INTO checkpoints(id,session_id,project_id,event,created_at) VALUES(?,?,?,?,?)",
                         ("sample-checkpoint", "sample-session", self.sample, "fixture", OLD))
            for name, pid in (("sample-job", self.sample), ("outside-job", self.other_id)):
                conn.execute("""
                    INSERT INTO jobs(id,project_id,scope_key,payload_json,payload_hash,idempotency_key,status,available_at,
                                     source_order,created_at,updated_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?)
                """, (name, pid, "project:" + pid, "{}", "hash", name, "done", OLD, OLD, OLD, OLD))
                conn.execute("INSERT INTO audit(id,job_id,event,created_at) VALUES(?,?,?,?)",
                             ("audit-" + name, name, "fixture", OLD))
            conn.execute("INSERT INTO context_events VALUES(?,?,?,?,?,?)",
                         ("sample-session", "context", "hash", "global-memory", 1, OLD))
            conn.execute("INSERT INTO context_events VALUES(?,?,?,?,?,?)",
                         ("outside-session", "context", "hash", "global-memory", 1, OLD))

    def invoke(self, *, apply=False, targets=('sample', 'demo-project')):
        return retire.run(self.config.path, self.coding, targets, apply=apply)

    def test_store_blocks_mismatched_collection_or_malformed_registry(self):
        import json
        import os
        import subprocess
        def identity(path):
            return subprocess.check_output(["/usr/bin/stat", "-c", "%i:%.9W", "--", path],
                                           text=True, env={"LC_ALL": "C"}).strip()
        registry = self.home / ".local/state/coding-project-sync/registry.json"
        registry.parent.mkdir(parents=True)
        key = "path:" + str(self.other)
        entry = {"phase": "live", "path": str(self.other), "agent": self.other_id}
        data = {"version": 1, "collection": str(self.coding), "root_id": identity(self.coding),
                "entries": {identity(self.other): entry}}
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}):
            registry.write_text(json.dumps(data))
            self.assertEqual(self.store.find_project_by_key(key)["id"], self.other_id)
            marker = self.data / "managed-collection.json"
            marker.write_text(json.dumps({k: data[k] for k in ("collection", "root_id", "version")}))
            registry.unlink()
            self.assertIsNone(self.store.find_project_by_key(key))
            with self.assertRaises(StoreError):
                self.store.get_or_create_project(key, "other", str(self.other))
            with self.store.connect() as db:
                db.execute("DELETE FROM project_aliases WHERE alias_key=?", (key,))
            with self.assertRaises(StoreError):
                self.store.get_or_create_project(key, "other", str(self.other))
            registry.write_text(json.dumps(data))
            self.assertEqual(self.store.get_or_create_project(key, "other", str(self.other)), self.other_id)
            for override in ({"root_id": "changed"}, {"entries": []}, {"version": 99},
                             {"collection": str(self.home / "unrelated")}):
                registry.write_text(json.dumps(dict(data, **override)))
                self.assertIsNone(self.store.find_project_by_key(key))

    def test_requires_explicit_unambiguous_target(self):
        for targets in ((), ("..",), ("nested/sample",), ("/sample",), ("sample", "sample")):
            with self.subTest(targets=targets), self.assertRaises(retire.Refused):
                self.invoke(targets=targets, apply=True)
        self.assertIsNotNone(self.store.find_project_by_id(self.sample))

    def test_return_during_backup_aborts_before_deletion(self):
        original = retire.backup_files
        def backup(*args):
            result = original(*args)
            (self.coding / "sample").mkdir()
            return result
        with mock.patch.object(retire, "backup_files", side_effect=backup):
            with self.assertRaises(retire.Refused):
                self.invoke(apply=True)
        self.assertIsNotNone(self.store.find_project_by_id(self.sample))

    def snapshot(self, table, where="1=1"):
        with self.store.connect() as conn:
            return [tuple(row) for row in conn.execute(f"SELECT * FROM {table} WHERE {where} ORDER BY 1")]

    def test_dry_run_does_not_write_and_apply_preserves_global_and_other_data(self):
        config_before = self.config.path.read_bytes()
        views = self.data / "views"
        untouched = {p: p.read_bytes() for p in (views / "global.md", views / f"project-{self.other_id}.md")}
        protected_rows = {
            "evidence": self.snapshot("evidence", "id IN ('shared-evidence','outside-evidence')"),
            "memories": self.snapshot("memories", "id IN ('global-memory','outside-candidate')"),
            "revisions": self.snapshot("revisions", "id='revision-global'"),
            "audit": self.snapshot("audit", "job_id='outside-job'"),
        }
        dry = self.invoke()
        self.assertEqual(dry["mode"], "dry-run")
        self.assertEqual([item["status"] for item in dry["targets"]], ["eligible", "eligible"])
        self.assertEqual(dry["targets"][0]["preserved_shared_evidence"], 1)
        self.assertFalse((self.data / "backups").exists())
        self.assertEqual(self.config.path.read_bytes(), config_before)

        result = self.invoke(apply=True)
        backup = Path(result["backup"])
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((backup / "memory.sqlite3").stat().st_mode), 0o600)
        self.assertEqual((backup / "config.toml").read_bytes(), config_before)
        with sqlite3.connect(backup / "memory.sqlite3") as saved:
            self.assertEqual(saved.execute("SELECT COUNT(*) FROM projects").fetchone()[0], 3)
            self.assertEqual(saved.execute("PRAGMA integrity_check").fetchone()[0], "ok")

        with self.store.connect() as conn:
            self.assertEqual([r[0] for r in conn.execute("SELECT id FROM projects")], [self.other_id])
            self.assertFalse(conn.execute("PRAGMA foreign_key_check").fetchall())
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM memory_evidence").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT memory_id,evidence_id FROM memory_evidence").fetchone()[:], ("global-memory", "shared-evidence"))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM memories_fts WHERE memories_fts MATCH 'sample'").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM context_events").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT epoch FROM scope_epochs WHERE scope_key='global'").fetchone()[0], 7)
        self.assertEqual(protected_rows["evidence"], self.snapshot("evidence", "id IN ('shared-evidence','outside-evidence')"))
        self.assertEqual(protected_rows["memories"], self.snapshot("memories", "id IN ('global-memory','outside-candidate')"))
        self.assertEqual(protected_rows["revisions"], self.snapshot("revisions", "id='revision-global'"))
        self.assertEqual(protected_rows["audit"], self.snapshot("audit", "job_id='outside-job'"))
        self.assertEqual(tomllib.loads(self.config.path.read_text())["projects"]["allow"], [self.other_id])
        self.assertIn("# Unrelated user comment.", self.config.path.read_text())
        self.assertFalse((views / f"project-{self.sample}.md").exists())
        self.assertFalse((views / f"project-{self.demo_id}.md").exists())
        candidates = (views / "candidates.md").read_text()
        self.assertNotIn("sample-candidate", candidates)
        self.assertIn("outside-candidate", candidates)
        self.assertTrue((self.demo / "README.md").exists())
        for path, content in untouched.items():
            self.assertEqual(path.read_bytes(), content)
        self.assertIsNone(self.invoke(apply=True)["backup"])

    def test_existing_sample_and_live_git_common_directory_block(self):
        (self.coding / "sample").mkdir()
        result = self.invoke(targets=("sample",))
        self.assertEqual(result["targets"][0]["status"], "blocked")
        with self.assertRaises(retire.Refused):
            self.invoke(apply=True)
        (self.coding / "sample").rmdir()
        common = self.other / ".git"
        common.mkdir()
        self.store.add_alias(f"git:{common}", self.sample)
        result = self.invoke(targets=("sample",))
        self.assertEqual(result["targets"][0]["status"], "blocked")
        self.assertIn("Git common directory", result["targets"][0]["reason"])

    def test_existing_demo_content_or_recent_session_blocks_only_authorized_targets(self):
        with self.store.transaction() as conn:
            self.add_memory(conn, "demo-data", self.demo_id, "active")
            conn.execute("UPDATE sessions SET last_seen_at=? WHERE id='sample-session'",
                         (datetime.now(timezone.utc).isoformat(),))
        plan = self.invoke()["targets"]
        self.assertEqual([item["status"] for item in plan], ["blocked", "blocked"])
        with self.assertRaises(retire.Refused):
            self.invoke(apply=True)
        self.assertFalse((self.data / "backups").exists())

    def test_other_missing_project_with_same_name_is_not_retired(self):
        elsewhere = self.home / "other-location" / "sample"
        other_sample = self.store.get_or_create_project("path:" + str(elsewhere), "sample", str(elsewhere))
        self.invoke(apply=True)
        self.assertIsNotNone(self.store.find_project_by_id(other_sample))

    def test_post_commit_stale_view_is_reported_without_restoring_retired_database(self):
        path = self.data / "views" / f"project-{self.sample}.md"
        original = retire.atomic_replace
        previous = path.read_bytes()

        def concurrent_renderer(target, contents, mode):
            original(target, contents, mode)
            if target.name == "manifest.json":
                path.write_bytes(previous)

        with mock.patch.object(retire, "atomic_replace", side_effect=concurrent_renderer):
            with self.assertRaisesRegex(retire.Refused, "retirement committed, but a target view"):
                self.invoke(apply=True)
        self.assertIsNone(self.store.find_project_by_id(self.sample))
        self.assertTrue(path.exists())

    def test_config_replace_failure_rolls_back_database_and_views(self):
        original = retire.atomic_replace
        before = self.config.path.read_bytes()
        view = self.data / "views" / f"project-{self.sample}.md"
        view_before = view.read_bytes()

        def fail_config_once(path, data, mode):
            if path == self.config.path and data != before:
                raise OSError("synthetic config write failure")
            return original(path, data, mode)

        with mock.patch.object(retire, "atomic_replace", side_effect=fail_config_once):
            with self.assertRaises(OSError):
                self.invoke(apply=True)
        self.assertIsNotNone(self.store.find_project_by_id(self.sample))
        self.assertEqual(view.read_bytes(), view_before)
        self.assertEqual(self.config.path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
