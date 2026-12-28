import asyncio
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

WRAPPER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WRAPPER))
import project_sync as sync
import project_lifecycle as life
sys.path.pop(0)


class ProjectSync(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.root = self.home / "Coding"
        self.root.mkdir()
        self.data = self.home / ".codex/agent-memory"
        self.data.mkdir(parents=True)
        self.agent = WRAPPER.parents[1] / "hooks/agent-memory/bin/agent_memory.py"
        self.enterContext(mock.patch.multiple(sync, HOME=self.home, DATA=self.data, AGENT=self.agent,
                                              COLLECTION=self.root, ENV={**sync.ENV, "HOME": str(self.home)}))

    def folder(self, name, plain=True):
        path = self.root / name
        path.mkdir(parents=True, exist_ok=True)
        if plain:
            (path / "README.md").write_text("test")
        return path

    def git(self, path, *args):
        subprocess.run(["/usr/bin/git", "-C", str(path), *args], env=sync.ENV, check=True, capture_output=True)

    def projects(self):
        projects, errors = sync.discover(self.root)
        self.assertEqual(errors, [])
        return projects

    def test_registry_with_a_changed_collection_cannot_route_reads(self):
        import json
        path = self.folder("project")
        env = {"HINDSIGHT_PROJECT_COLLECTION": str(self.root)}
        registry = self.home / ".local/state/coding-project-sync/registry.json"
        registry.parent.mkdir(parents=True)
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}):
            with self.assertRaises(ValueError):
                sync.api.managed_bank(path, env)
            for data in ({"collection": "/elsewhere"}, {"collection": str(self.root),
                         "version": 1, "root_id": sync.api.directory_id(self.root), "entries": []}):
                registry.write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    sync.api.managed_bank(path, env)

    def test_independent_nested_repos_but_no_worktrees_symlinks_or_builds(self):
        main = self.folder("main")
        self.git(main, "init")
        self.git(main, "-c", "user.email=a@example.invalid", "-c", "user.name=Test",
                 "commit", "--allow-empty", "-m", "init")
        self.git(main, "worktree", "add", "--detach", str(self.root / "linked"))
        (self.root / "link").symlink_to(main)
        self.folder("empty", False)
        for name in ("node_modules/dependency", ".private/cache", "app-worktrees/pr", "main/build/temp"):
            self.git(self.folder(name), "init")
        nested = self.folder("main/tools/test")
        self.git(nested, "init")
        self.folder("docs/src")
        self.assertEqual(self.projects(), [sync.Project(self.root / "docs", False),
                                           sync.Project(main, True), sync.Project(nested, True)])

    def test_empty_marker_only_for_same_live_plain_directory(self):
        import json
        root = self.folder("plain")
        token = sync.api.directory_id(root)
        registry = self.home / ".local/state/coding-project-sync/registry.json"
        registry.parent.mkdir(parents=True)
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(self.home)}))
        row = {"path": str(root), "phase": "live", "git": False}

        def record(**updates):
            registry.write_text(json.dumps({
                "version": 1, "root_id": sync.api.directory_id(self.root),
                "collection": str(self.root), "entries": {token: dict(row, **updates)}}))

        marker = root / ".git"
        marker.mkdir()
        self.assertTrue(sync.discover(self.root)[1])
        record()
        project, = self.projects()
        self.assertEqual(project, sync.Project(root, False))
        project.validate()
        for changed in ({"git": True}, {"phase": "archived"}, {"path": str(self.home)}):
            record(**changed)
            self.assertTrue(sync.discover(self.root)[1])
        record()
        other = self.folder("other")
        self.git(other, "init")
        self.assertEqual(self.projects(), [sync.Project(other, True), project])
        marker.rmdir()
        marker.symlink_to(self.home, target_is_directory=True)
        self.assertEqual(self.projects(), [sync.Project(other, True)])
        with self.assertRaises(ValueError):
            project.validate()
        marker.unlink()
        marker.mkdir()
        (marker / "partial").touch()
        self.assertTrue(sync.discover(self.root)[1])
        with self.assertRaises(ValueError):
            project.validate()
        root.rename(self.home / "away")
        (self.folder("plain") / ".git").mkdir()
        self.assertTrue(sync.discover(self.root)[1])
        self.git(root, "init")
        self.assertEqual(self.projects(), [sync.Project(other, True), sync.Project(root, True)])

    def test_incomplete_checkout_and_root_replacement(self):
        path = self.folder("demo")
        project, = self.projects()
        (path / ".git").mkdir()
        self.assertTrue(sync.discover(self.root)[1])
        with self.assertRaises(ValueError):
            project.validate()
        path.rename(self.home / "moved")
        path.symlink_to(self.home / "moved")
        with self.assertRaises(ValueError):
            project.validate()
        self.assertEqual(self.projects(), [])

    def test_agent_memory_add_alias_and_opt_out_with_real_cli(self):
        path = self.folder("new project")
        (self.data / "config.toml").write_text('mode = "active"\nlearn = true\nuse = true\n')
        cmd = ["/usr/bin/python3", "-IBS", str(self.agent), "projects"]
        self.assertEqual(sync.run_cli([*cmd, "list", "--json"]), [])
        self.assertEqual(len(list(sync.agent_memory(self.projects(), False))), 1)
        self.assertEqual(sync.run_cli([*cmd, "list", "--json"]), [])
        self.assertEqual(len(list(sync.agent_memory(self.projects(), True))), 1)
        row, = sync.run_cli([*cmd, "list", "--json"])
        self.assertTrue(row["allowed"])
        self.assertEqual(row["memory_count"], 0)
        self.git(path, "init")
        projects = self.projects()
        self.assertEqual(list(sync.agent_memory(projects, True)), projects)
        self.assertEqual(list(sync.agent_memory(projects, True)), [])
        with closing(sqlite3.connect(self.data / "memory.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT project_id FROM project_aliases WHERE alias_key=?",
                                        (projects[0].key,)).fetchone(), (row["id"],))
        self.assertEqual(sync.run_cli([*cmd, "list", "--json"]), [row])
        sync.run_cli([*cmd, "disable", row["id"], "--json"])
        self.assertEqual(list(sync.agent_memory(projects, True)), [])
        self.assertFalse(sync.run_cli([*cmd, "list", "--json"])[0]["allowed"])

    def test_graph_pagination_and_collisions(self):
        paths = [self.folder("one/tool"), self.folder("two/tool")]
        for path in paths:
            self.git(path, "init")
        projects = self.projects()
        indexed = {"tool": self.home / "existing", "other": self.home / "other"}
        calls = []

        def cbm(tool, *flags):
            options = dict(zip(flags[::2], flags[1::2]))
            if tool == "list_projects":
                i = int(options["--offset"])
                name = list(indexed)[i]
                return {"projects": [{"name": name, "root_path": str(indexed[name])}],
                        "has_more": i + 1 < len(indexed), "next_offset": i + 1, "total": len(indexed)}
            self.assertEqual(tool, "index_repository")
            self.assertNotIn(options["--name"], indexed)
            self.assertEqual(options["--persistence"], "false")
            indexed[options["--name"]] = Path(options["--repo-path"])
            calls.append(options["--name"])

        with mock.patch.object(sync, "cbm", side_effect=cbm):
            self.assertEqual(list(sync.codebase(projects, False)), projects)
            self.assertEqual(calls, [])
            self.assertEqual(list(sync.codebase(projects, True)), projects)
            self.assertEqual(list(sync.codebase(projects, True)), [])
            self.assertEqual(len(set(calls)), 2)
            self.assertEqual(indexed["tool"], self.home / "existing")

    def test_missing_graph_inventory_never_creates_an_index(self):
        self.folder("demo")
        with mock.patch.object(sync, "cbm", return_value={"projects": [], "has_more": False, "total": 1}) as client:
            with self.assertRaises(ValueError):
                list(sync.codebase(self.projects(), True))
            self.assertEqual(client.call_count, 1)

    def test_one_failure_does_not_starve_later_projects(self):
        self.folder("a")
        self.folder("b")
        projects = self.projects()
        failures = []
        with mock.patch.object(sync, "graphs", return_value={}), \
             mock.patch.object(sync, "label", side_effect=[ValueError("private"), "b"]):
            self.assertEqual(list(sync.codebase(projects, False, failures)), projects[1:])
        self.assertEqual(failures, ["ValueError"])

    @unittest.skipUnless(os.environ.get("SYNC_TEST_CBM"), "requires an isolated CLI and an empty test cache")
    def test_real_graph_roundtrip(self):
        # Only run with the documented, disposable namespace. Never reuse a live graph.
        self.assertEqual(Path(os.environ["SYNC_TEST_CBM"]), Path("/cbm"))
        self.assertFalse(Path("/home").exists())
        self.enterContext(mock.patch.object(sync, "CBM", Path("/cbm")))
        self.assertEqual(sync.graphs(), {})
        state = self.home / "state"
        state.mkdir()
        old = self.folder("synthetic_source")
        (old / "demo.py").write_text("def fixture():\n    return 7\n")
        project, = self.projects()
        self.assertEqual(list(sync.codebase([project], True)), [project])
        name = life.graph_name(sync.graphs(), project)
        self.assertTrue(name)
        row = dict(graph=name, path=str(old), agent="synthetic")
        new = old.rename(self.root / "synthetic_target")
        row["archive"] = life.graph_snapshot(state, row)
        life.retire_graph(state, row)
        self.assertEqual(sync.graphs(), {})
        project, = self.projects()
        new_name = life.restore_graph(state, row, project)
        self.assertEqual(sync.graphs(), {new_name: new})
        self.assertTrue(life.read_archive(state, row)["files"]["graph.db"])

    def test_index_appears_while_registering(self):
        path = self.folder("a")
        with mock.patch.object(sync, "graphs", side_effect=[{}, {"agent-created": path}]), \
             mock.patch.object(sync, "cbm") as client:
            self.assertEqual(list(sync.codebase(self.projects(), True)), [])
            client.assert_not_called()

    def test_no_llm_policy_is_mandatory(self):
        env = self.home / ".config/hindsight/env"
        env.parent.mkdir(parents=True)
        env.write_text(f'HINDSIGHT_PROJECT_COLLECTION="{self.root}"\n')
        with mock.patch.object(sync.api, "configured_approved_dirs", return_value=[str(self.root)]), \
             mock.patch.object(sync.http.client, "HTTPConnection") as client:
            response = client.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"status":"healthy","database":"connected"}'
            response.getheader.return_value = None
            with self.assertRaises(ValueError):
                sync.local_hindsight()
            response.getheader.return_value = "no-llm-v1"
            sync.local_hindsight()
            client.assert_called_with("127.0.0.1", 8888, timeout=4)

    def test_legacy_bank_and_agent_first_registration(self):
        existing, fresh = [sync.Project(self.folder(name), False) for name in ("old", "new")]
        db = mock.AsyncMock()
        db.fetch.side_effect = [[("coding-agent::old", "old"), (fresh.address, fresh.address)],
                                [("old", "coding-agent::old", True), (existing.address, "coding-agent::old", False)]]

        async def run():
            return [p async for p in sync.register_banks(db, [existing, fresh], False)]
        self.assertEqual(asyncio.run(run()), [fresh])
        db.execute.assert_not_called()

    def test_hindsight_labels_are_readable_and_unique(self):
        first, second = [sync.Project(self.folder(name), True) for name in ("a/b", "a.b")]
        self.assertEqual(sync.label(first, self.root, set()), "a.b")
        self.assertNotEqual(sync.label(second, self.root, {"a.b"}), "a.b")
        self.assertNotEqual(first.address, second.address)

    def test_unavailable_backend_does_not_block_others(self):
        with mock.patch.object(sync, "agent_memory", side_effect=OSError("private")), \
             mock.patch.object(sync, "hindsight", return_value=0) as hs, \
             mock.patch.object(sync, "codebase", return_value=[]) as cb, \
             mock.patch("builtins.print") as output:
            self.assertEqual(sync.sync(True), 1)
            hs.assert_awaited_once()
            cb.assert_called_once()
            self.assertNotIn("private", output.call_args.args[0])


    @unittest.skipUnless(os.environ.get("SYNC_TEST_PGBIN"), "requires local PostgreSQL with pgvector and Hindsight venv")
    def test_real_hindsight_empty_bank_and_native_indexes(self):
        """Start a disposable, socket-only cluster. Never connect to the user's database."""
        import asyncpg
        env, pgdata = self.cluster()

        async def run():
            db = await asyncpg.connect(user="tester", host=str(self.home), database="postgres", port=5432)
            try:
                self.assertEqual(Path(await db.fetchval("SHOW data_directory")), pgdata)
                await db.execute("""
                    CREATE EXTENSION vector;
                    CREATE TABLE banks(bank_id text PRIMARY KEY, name text, disposition jsonb, mission text,
                                       internal_id uuid);
                    CREATE TABLE bank_aliases(alias text PRIMARY KEY, bank_id text REFERENCES banks,
                                              is_primary boolean);
                    CREATE TABLE memory_units(bank_id text REFERENCES banks, fact_type text, embedding vector(3));
                """)
                self.folder("example")
                self.folder("early")
                early, example = self.projects()
                await db.execute("INSERT INTO banks(bank_id,name) VALUES($1,$1)", early.address)
                self.assertEqual([p async for p in sync.register_banks(db, self.projects(), True)], [early, example])
                self.assertEqual([p async for p in sync.register_banks(db, self.projects(), True)], [])
                self.assertEqual(await db.fetchval("SELECT count(*) FROM banks"), 2)
                self.assertEqual(await db.fetchval("SELECT count(*) FROM bank_aliases WHERE is_primary"), 2)
                self.assertEqual(await db.fetchval("SELECT bank_id FROM bank_aliases WHERE alias='example'"),
                                 example.address)
                self.assertEqual(await db.fetchval("SELECT count(*) FROM pg_indexes WHERE tablename='memory_units'"), 3)
                self.assertEqual(await db.fetchval("SELECT count(*) FROM memory_units"), 0)
            finally:
                await db.close()

        with mock.patch.dict(os.environ, env, clear=True):
            sync.api.sanitize_environment(os.environ)
            asyncio.run(run())

    def cluster(self):
        pgbin = Path(os.environ["SYNC_TEST_PGBIN"]).resolve(strict=True)
        pgdata = self.home / "pg"
        env = {**sync.ENV, "LC_ALL": "C", "HOME": str(self.home)}
        subprocess.run([pgbin / "initdb", "-D", pgdata, "-U", "tester", "--no-sync", "-E", "UTF8"],
                       env=env, check=True, capture_output=True)
        ctl = [pgbin / "pg_ctl", "-D", pgdata, "-w"]
        subprocess.run([*ctl, "-l", self.home / "server.log", "-o",
                        f"-k {self.home} -c listen_addresses='' -c fsync=off", "start"],
                       env=env, check=True, capture_output=True)
        self.addCleanup(subprocess.run, [*ctl, "-m", "fast", "stop"], env=env, check=True, capture_output=True)
        return env, pgdata

    @unittest.skipUnless(os.environ.get("SYNC_TEST_PGBIN"), "requires a disposable local PostgreSQL cluster")
    def test_project_lifecycle(self):
        import asyncpg
        import json
        state = self.home / ".local/state/coding-project-sync"
        state.mkdir(parents=True)
        cache = self.home / ".cache/codebase-memory-mcp"
        cache.mkdir(parents=True)
        env, pgdata = self.cluster()
        policy = {"HINDSIGHT_PROJECT_COLLECTION": str(self.root)}
        registry = state / "registry.json"
        (self.data / "config.toml").write_text('mode = "active"\nlearn = true\nuse = true\n')
        cmd = ["/usr/bin/python3", "-IBS", str(self.agent), "projects"]
        self.assertEqual(sync.run_cli([*cmd, "list", "--json"]), [])
        known = {}
        adr = {}

        def cbm(tool, *flags):
            options = dict(zip(flags[::2], flags[1::2]))
            if tool == "index_repository":
                name, path = options["--name"], options["--repo-path"]
                self.assertNotIn(name, known)
                known[name] = Path(path)
                with closing(sqlite3.connect(cache / (name + ".db"))) as graph, graph:
                    graph.execute("CREATE TABLE projects (name TEXT,root_path TEXT)")
                    graph.execute("INSERT INTO projects VALUES(?,?)", (name, path))
            elif tool == "delete_project":
                name = options["--project"]
                del known[name]
                adr.pop(name, None)
                (cache / (name + ".db")).unlink()
            elif tool == "manage_adr":
                if "--args-file" in options:
                    item = json.loads(Path(options["--args-file"]).read_text())
                    adr[item["project"]] = item["content"]
                else:
                    return {"content": adr.get(options["--project"], "")}
            else:
                self.fail(tool)

        async def connect():
            db = await asyncpg.connect(user="tester", host=str(self.home), database="postgres", port=5432)
            self.assertEqual(Path(await db.fetchval("SHOW data_directory")), pgdata)
            return db

        async def test(db):
            await db.execute("""
                CREATE EXTENSION vector;
                CREATE TABLE banks(bank_id text PRIMARY KEY, name text, disposition jsonb, mission text,
                                   internal_id uuid);
                CREATE TABLE bank_aliases(alias text PRIMARY KEY, bank_id text REFERENCES banks,
                                          is_primary boolean);
                CREATE UNIQUE INDEX sole_primary ON bank_aliases(bank_id) WHERE is_primary;
                CREATE TABLE memory_units(bank_id text REFERENCES banks, fact_type text, embedding vector(3));
            """)
            path = self.folder("first")
            first, = self.projects()
            token = sync.api.directory_id(path)
            list(sync.agent_memory([first], True))
            list(sync.codebase([first], True))
            self.assertEqual([p async for p in sync.register_banks(db, [first], True)], [first])
            await db.execute("INSERT INTO memory_units VALUES($1,'world','[1,2,3]')", first.address)
            pid = life.agent_id(first)
            with closing(life.agent_db(True)) as am, am:
                am.execute("INSERT INTO scope_epochs VALUES(?,7,1,'timestamp')", ("project:" + pid,))
                am.execute("""INSERT INTO memories
                    (id,canonical_key,scope,project_id,title,statement,kind,status,origin,source_order,created_at,updated_at)
                    VALUES('saved','fixture','project',?,'Record','Verified statement','fact','active',
                           'verified','1','timestamp','timestamp')""", (pid,))
            adr["first"] = "Decision made by a project agent."
            self.assertEqual(await life.reconcile(state, True, initialize=True), 0)
            initial = registry.read_bytes()
            # A transient empty marker on a known plain project must leave all stores untouched.
            placeholder = path / ".git"
            placeholder.mkdir()
            self.assertEqual(await life.reconcile(state, True), 0)
            self.assertEqual(registry.read_bytes(), initial)
            self.assertEqual(life.agent_id(first), pid)
            self.assertEqual(sync.api.managed_bank(path, policy), first.address)
            self.assertEqual(known, {"first": path})
            self.assertFalse((state / "archives").exists())
            placeholder.rmdir()
            marker = self.data / "managed-collection.json"
            self.assertEqual(json.loads(marker.read_text())["root_id"], sync.api.directory_id(self.root))
            registry.unlink()
            with self.assertRaises(ValueError):
                await life.reconcile(state, True, initialize=True)
            self.assertFalse(registry.exists())
            registry.write_bytes(initial)
            moved = path.rename(self.root / "changed")
            with self.assertRaises(ValueError):
                sync.api.managed_bank(moved, policy)
            self.assertEqual(await life.reconcile(state, False), 0)
            self.assertEqual(registry.read_bytes(), initial)
            # Simulate a restart between a verified graph retirement and the SQL rebind.
            with mock.patch.object(life, "move_agent", side_effect=OSError("interrupted")):
                self.assertEqual(await life.reconcile(state, True), 1)
            self.assertEqual(json.loads(registry.read_text())["entries"][token]["phase"], "parking")
            self.assertFalse(known)
            self.assertEqual(await life.reconcile(state, True), 0)
            self.assertEqual(sync.api.managed_bank(moved, policy), first.address)
            self.assertEqual(life.agent_id(sync.Project(moved, False)), pid)
            self.assertEqual(set(known), {"changed"})
            self.assertEqual(adr["changed"], "Decision made by a project agent.")
            self.assertEqual(await db.fetchval("SELECT count(*) FROM banks"), 1)
            self.assertEqual(await db.fetchval("SELECT name FROM banks"), "changed")
            self.assertEqual(await life.reconcile(state, True), 0)
            self.assertEqual(len(list((state / "archives").iterdir())), 1)

            # Path reuse must allocate fresh identities even if the old id was a path hash.
            self.folder("first")
            with self.assertRaises(ValueError):
                sync.api.managed_bank(path, policy)
            self.assertEqual(await life.reconcile(state, True), 0)
            self.assertNotEqual(sync.api.managed_bank(path, policy), first.address)
            self.assertNotEqual(life.agent_id(first), pid)
            self.assertEqual(len(sync.run_cli([*cmd, "list", "--json"])), 2)
            self.assertEqual(await db.fetchval("SELECT count(*) FROM banks"), 2)

            outside = moved.rename(self.home / "outside")
            self.assertEqual(await life.reconcile(state, True, now=100), 0)
            self.assertEqual(await life.reconcile(state, True, now=200), 0)
            self.assertIn("changed", known)
            with mock.patch.object(sync, "discover", return_value=([], ["PermissionError"])):
                with self.assertRaises(ValueError):
                    await life.reconcile(state, True, now=300)
            self.assertIn("changed", known)
            self.assertEqual(await life.reconcile(state, True, now=300), 0)
            self.assertNotIn(pid, life.config())
            self.assertEqual(set(known), {"first"})
            self.assertEqual(len(sync.run_cli([*cmd, "list", "--json"])), 1)
            self.assertEqual(json.loads(registry.read_text())["entries"][token]["phase"], "archived")

            restored = outside.rename(self.root / "returned")
            self.assertEqual(await life.reconcile(state, True, now=400), 0)
            self.assertEqual(life.agent_id(sync.Project(restored, False)), pid)
            self.assertIn(pid, life.config())
            self.assertEqual(adr["returned"], "Decision made by a project agent.")
            self.assertEqual(sync.api.managed_bank(restored, policy), first.address)
            self.assertEqual(await db.fetchval("SELECT bank_id FROM memory_units"), first.address)
            with closing(life.agent_db()) as am:
                self.assertEqual(am.execute("SELECT project_id,statement FROM memories").fetchall(),
                                 [(pid, "Verified statement")])
                self.assertEqual(am.execute("SELECT epoch,paused FROM scope_epochs WHERE scope_key=?",
                                            ("project:" + pid,)).fetchone(), (7, 1))
            self.assertEqual(await life.reconcile(state, True, now=450), 0)
            self.assertEqual(set(known), {"returned", "first"})

            halfway = restored.rename(self.root / "halfway")
            with mock.patch.object(life, "restore_graph", side_effect=OSError("interrupted")):
                self.assertEqual(await life.reconcile(state, True, now=500), 1)
            final = halfway.rename(self.root / "final")
            self.assertEqual(await life.reconcile(state, True, now=501), 0)
            self.assertEqual(life.agent_id(sync.Project(final, False)), pid)
            self.assertEqual(sync.api.managed_bank(final, policy), first.address)
            self.assertEqual(adr["final"], "Decision made by a project agent.")
            self.assertEqual(set(known), {"final", "first"})
            self.assertEqual(len(sync.run_cli([*cmd, "list", "--json"])), 2)
            self.assertEqual(await db.fetchval("SELECT count(*) FROM banks"), 2)

        async def run():
            db = await connect()
            try:
                await test(db)
            finally:
                await db.close()

        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(sync, "graphs", side_effect=lambda: known.copy()), \
                mock.patch.object(sync, "cbm", side_effect=cbm), mock.patch.object(sync, "hindsight_db", connect):
            sync.api.sanitize_environment(os.environ)
            asyncio.run(run())
