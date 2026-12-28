"""Crash-recoverable local project identities and reversible retirement for project_sync."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import tomllib
import uuid

import project_sync as sync
from project_sync import api, require

GRACE = 120


def atomic(path, value):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        json.dump(value, f, ensure_ascii=False, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def config():
    settings = tomllib.loads((sync.DATA / "config.toml").read_text())
    require(settings["mode"] == "active" and not settings.get("vault", {}).get("enabled"))
    require(Path(settings.get("data_dir", sync.DATA)).expanduser().resolve() == sync.DATA)
    return set(settings.get("projects", {}).get("allow", ()))


def agent_db(write=False):
    uri = (sync.DATA / "memory.sqlite3").as_uri() + ("?mode=rw" if write else "?mode=ro")
    return sqlite3.connect(uri, uri=True, timeout=5)


def agent_id(project):
    with closing(agent_db()) as db:
        rows = db.execute("""SELECT id FROM projects WHERE root_hint=? OR canonical_key=?
                             UNION SELECT project_id FROM project_aliases WHERE alias_key=?""",
                          (str(project.path), project.key, project.key)).fetchall()
    require(len(rows) <= 1)
    return rows[0][0] if rows else None


def permission(pid, allow):
    if (pid in config()) != allow:
        sync.run_cli(["/usr/bin/python3", "-IBS", str(sync.AGENT), "projects",
                      "enable" if allow else "disable", pid, "--json"])
        require((pid in config()) == allow)


def move_agent(row, project=None):
    """Keep memories, evidence, sessions, tombstones and pause flags on their original UUID."""
    pid = row["agent"]
    old = row["path"]
    parked = "archived:" + pid
    key = project.key if project else parked
    old_keys = {f"path:{old}", f"git:{old}/.git"}
    root = str(project.path) if project else None
    title = project.path.name if project else "Arşiv · " + Path(old).name
    if not project:
        permission(pid, False)
    with closing(agent_db(True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        require(not db.execute("SELECT 1 FROM scope_epochs WHERE scope_key='global' AND paused=1").fetchone())
        before, = db.execute("SELECT canonical_key FROM projects WHERE id=?", (pid,)).fetchone()
        require(before in old_keys | {parked, key})
        aliases = {x[0] for x in db.execute("SELECT alias_key FROM project_aliases WHERE project_id=?", (pid,))}
        require(aliases <= old_keys | {key})
        if project:
            require(not db.execute("SELECT 1 FROM project_aliases WHERE alias_key=? AND project_id<>?",
                                   (key, pid)).fetchone())
        db.execute("DELETE FROM project_aliases WHERE project_id=?", (pid,))
        db.execute("UPDATE projects SET canonical_key=?,root_hint=?,display_name=? WHERE id=?", (key, root, title, pid))
        if project:
            db.execute("INSERT INTO project_aliases(alias_key,project_id,created_at) VALUES(?,?,datetime('now'))",
                       (key, pid))
    if project and row["allowed"]:
        permission(pid, True)


def sqlite_copy(source, target, name, root):
    require(source.is_file() and not source.is_symlink() and not target.exists())
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src, \
            closing(sqlite3.connect(target)) as dest:
        src.backup(dest)
        require(dest.execute("PRAGMA quick_check").fetchall() == [("ok",)])
        if root:
            require(dest.execute("SELECT root_path FROM projects WHERE name=?", (name,)).fetchall() == [(root,)])
        dest.execute("PRAGMA journal_mode=DELETE")
    with target.open("rb") as f:
        os.fsync(f.fileno())
        return hashlib.file_digest(f, "sha256").hexdigest()


def graph_name(known, project):
    names = [name for name, path in known.items() if path == project.path]
    require(len(names) <= 1)
    return names[0] if names else None


def graph_adr(name):
    return sync.cbm("manage_adr", "--project", name, "--mode", "get", "--format", "json")["content"]


def graph_snapshot(state, row):
    """Back up the live SQLite snapshot including WAL and any separate ADR store."""
    name = row["graph"]
    require(re.fullmatch(r"[A-Za-z0-9_.-]+", name) and not name.startswith("."))
    base = sync.HOME / ".cache/codebase-memory-mcp"
    source = base / (name + ".db")
    sidecar = base / (name + ".db.adr.db")
    dest = state / "archives" / uuid.uuid4().hex
    dest.mkdir(mode=0o700, parents=True)
    require(sync.graphs().get(name) == Path(row["path"]))
    files = {"graph.db": sqlite_copy(source, dest / "graph.db", name, row["path"])}
    if sidecar.exists():
        files["adr.db"] = sqlite_copy(sidecar, dest / "adr.db", name, None)
    adr = graph_adr(name)
    require(isinstance(adr, str))
    atomic(dest / "manifest.json", {"project": row, "files": files, "adr": adr})
    return dest.name


def read_archive(state, row):
    require(re.fullmatch("[0-9a-f]{32}", row["archive"]))
    dest = state / "archives" / row["archive"]
    manifest = json.loads((dest / "manifest.json").read_text())
    require(manifest["project"]["agent"] == row["agent"] and "graph.db" in manifest["files"])
    for file, expected in manifest["files"].items():
        require(file in ("graph.db", "adr.db"))
        with (dest / file).open("rb") as f:
            require(hashlib.file_digest(f, "sha256").hexdigest() == expected)
    return manifest


def retire_graph(state, row):
    name = row["graph"]
    manifest = read_archive(state, row)
    require(manifest["project"]["path"] == row["path"] and manifest["project"]["graph"] == name)
    known = sync.graphs()
    if name in known:
        require(str(known[name]) == row["path"] and graph_adr(name) == manifest["adr"])
        # The CLI is the only writer of live CBM graph files.
        sync.cbm("delete_project", "--project", name)
        require(name not in sync.graphs())


def restore_graph(state, row, project):
    known = sync.graphs()
    name = graph_name(known, project)
    if not name:
        list(sync.codebase([project], True))
        name = graph_name(sync.graphs(), project)
    require(name)
    if row.get("archive"):
        previous = read_archive(state, row)["adr"]
        if previous:
            current = graph_adr(name)
            require(not current or current == previous)
            if not current:
                with tempfile.NamedTemporaryFile("w", dir=state) as data:
                    json.dump({"project": name, "mode": "update", "content": previous, "format": "json"}, data)
                    data.flush()
                    sync.cbm("manage_adr", "--args-file", data.name)
                require(graph_adr(name) == previous)
    return name


async def bank_inventory(db):
    banks = dict(await db.fetch("SELECT bank_id,name FROM banks"))
    paths = {}
    labels = {}
    for alias, bank, primary in await db.fetch("SELECT alias,bank_id,is_primary FROM bank_aliases"):
        require(alias not in banks and bank in banks)
        paths[alias] = bank
        if primary:
            require(bank not in labels)
            labels[bank] = alias
    return banks, paths, labels


async def move_bank(db, row, project=None):
    bank = row["bank"]
    async with db.transaction():
        await db.execute("SET LOCAL lock_timeout='2s'")
        await db.execute("LOCK TABLE banks, bank_aliases IN SHARE ROW EXCLUSIVE MODE")
        banks, aliases, labels = await bank_inventory(db)
        parked = "archived-" + row["agent"]
        if bank not in banks:
            require(project and not row.get("archive") and bank not in aliases)
            from hindsight_api.engine.db.ops_postgresql import PostgreSQLOps
            from hindsight_api.engine.retain import bank_utils
            await bank_utils.create_bank_row_on_conn(db, bank, ops=PostgreSQLOps())
        taken = set(banks) | {a for a, b in aliases.items() if b != bank}
        title = sync.label(project, sync.COLLECTION, taken) if project else parked
        require(title not in taken and labels.get(bank) in (None, row.get("label"), parked, title))
        # The physical bank, document ids, source text, vectors and references stay intact.
        if bank in labels:
            await db.execute("UPDATE bank_aliases SET alias=$1 WHERE bank_id=$2 AND is_primary", title, bank)
        else:
            await db.execute("INSERT INTO bank_aliases(alias,bank_id,is_primary) VALUES($1,$2,true)", title, bank)
        if not project:
            await db.execute("DELETE FROM bank_aliases WHERE bank_id=$1 AND alias=$2 AND NOT is_primary",
                             bank, api.session_address(Path(row["path"])))
        elif project.address != bank and project.address not in taken and project.address not in aliases:
            await db.execute("INSERT INTO bank_aliases(alias,bank_id,is_primary) VALUES($1,$2,false)",
                             project.address, bank)
        await db.execute("UPDATE banks SET name=$1 WHERE bank_id=$2", title, bank)
    return title


def verify_project(project, token):
    project.validate()
    require(api.directory_id(project.path) == token and project.path.is_relative_to(sync.COLLECTION))


def absent(path, token):
    """An inaccessible directory, symlink or incomplete checkout is never a deletion."""
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    return (path.is_dir() and not path.is_symlink() and path.resolve() == path
            and api.directory_id(path) != token)


async def initialize_registry(path, projects, db):
    require(not path.exists() and projects)
    graphs = sync.graphs()
    banks, aliases, labels = await bank_inventory(db)
    entries = {}
    for token, project in projects.items():
        verify_project(project, token)
        bank = aliases.get(project.address, project.address)
        pid = agent_id(project)
        graph = graph_name(graphs, project)
        require(bank in banks and bank in labels and pid and graph)
        entries[token] = dict(path=str(project.path), phase="live", bank=bank,
                              label=labels[bank], agent=pid, graph=graph, git=project.git)
    for key in ("agent", "bank", "graph"):
        require(len({r[key] for r in entries.values()}) == len(entries))
    return dict(version=1, collection=str(sync.COLLECTION), root_id=api.directory_id(sync.COLLECTION),
                entries=entries)


async def park(state, db, token, row, save):
    require(absent(Path(row["path"]), token))
    if row["phase"] != "parking":
        banks, _, labels = await bank_inventory(db)
        previous = sync.Project(Path(row["path"]), row["git"])
        partial = row["phase"] == "binding"
        pid = agent_id(previous)
        if partial and not pid and not row.get("agent"):
            # Registration stopped before creating any managed resources.
            require(not row.get("bank") and not row.get("graph"))
            row["phase"] = "archived"
            save()
            return
        require(pid and row.get("agent", pid) == pid)
        row["agent"] = pid
        if row.get("bank") in banks:
            require(labels.get(row["bank"]) in (row.get("label"), "archived-" + pid))
            row["label"] = labels.get(row["bank"])
        else:
            require(partial and not row.get("label"))
        name = graph_name(sync.graphs(), previous)
        if name:
            require(partial or name == row["graph"])
            row["graph"] = name
            row["archive"] = graph_snapshot(state, row)
        else:
            # An interrupted bind may not yet have produced a graph. Keep its previous backup.
            require(partial)
        if not partial or "allowed" not in row:
            row["allowed"] = pid in config()
        row.update(retire_index=bool(name), phase="parking")
        save()
    require(absent(Path(row["path"]), token))
    if row["retire_index"]:
        retire_graph(state, row)
    move_agent(row)
    if row.get("label"):
        await move_bank(db, row)
    row["phase"] = "archived"
    row.pop("retire_index", None)
    row.pop("missing", None)
    save()


async def bind(state, db, token, row, project, save):
    verify_project(project, token)
    if row.get("agent") and "allowed" in row:
        move_agent(row, project)
    else:
        list(sync.agent_memory([project], True))
        pid = agent_id(project)
        require(pid and row.get("agent", pid) == pid)
        row["agent"] = pid
        save()
    if not row.get("bank"):
        banks, aliases, _ = await bank_inventory(db)
        bank = project.address
        # A real bank id always wins over a path alias. A new occupant must have
        # an independent bank even if the former occupant's id was its path hash.
        if bank in banks or bank in aliases:
            bank = api.session_address("new:" + token + ":" + str(project.path))
        require(bank not in banks and bank not in aliases)
        row["bank"] = bank
        save()
    row["label"] = await move_bank(db, row, project)
    save()
    row["graph"] = restore_graph(state, row, project)
    verify_project(project, token)
    require(agent_id(project) == row["agent"])
    row.update(phase="live", git=project.git)
    save()


def pin_collection(data, apply):
    # Keep this proof beside the Agent Memory database, not in the sync state
    # directory. Losing a registry must never turn a managed path into a legacy one.
    marker = sync.DATA / "managed-collection.json"
    identity = {key: data[key] for key in ("version", "collection", "root_id")}
    require(not marker.is_symlink())
    try:
        previous = json.loads(marker.read_text())
    except FileNotFoundError:
        if apply:
            atomic(marker, identity)
    else:
        require(previous == identity)


async def reconcile(state, apply, initialize=False, now=None):
    now = time.time() if now is None else now
    scanned, errors = sync.discover(sync.COLLECTION)
    require(not errors)
    projects = {api.directory_id(p.path): p for p in scanned}
    require(len(scanned) == len(projects))
    path = state / "registry.json"
    require(not path.is_symlink())
    if initialize:
        require(not (sync.DATA / "managed-collection.json").exists())
        db = await sync.hindsight_db()
        try:
            data = await initialize_registry(path, projects, db)
            if apply:
                atomic(path, data)
                pin_collection(data, True)
            print(json.dumps({"adopted" if apply else "matched": len(projects)}))
            return 0
        finally:
            await db.close()
    data = json.loads(path.read_text())
    require(data["version"] == 1 and data["collection"] == str(sync.COLLECTION)
            and data["root_id"] == api.directory_id(sync.COLLECTION))
    entries = data["entries"]
    report = dict(apply=apply, projects=len(projects), renamed=0, archived=0, restored=0,
                  added=0, waiting=0, repaired=0)
    moved = set()
    failures = []

    def save():
        if apply:
            atomic(path, data)

    db = None
    try:
        db = await sync.hindsight_db()
        config()
        pin_collection(data, apply)
        with closing(agent_db()) as am:
            require(not am.execute("SELECT 1 FROM scope_epochs WHERE scope_key='global' AND paused=1").fetchone())
        # Free old names first. No new binding may race a pending or failed retirement.
        for token, row in list(entries.items()):
            with sync.individual(failures):
                old = Path(row["path"])
                require(old.is_relative_to(sync.COLLECTION) and old != sync.COLLECTION)
                project = projects.get(token)
                if row["phase"] == "archived":
                    continue
                require(row["phase"] in ("live", "parking", "binding"))
                if project and project.path == old:
                    if row["phase"] == "parking":
                        # Restore in place if a previously missing folder returned mid-operation.
                        row["phase"] = "binding"
                        save()
                    if row.pop("missing", None) is not None:
                        save()
                    continue
                if row["phase"] != "parking":
                    if not absent(old, token):
                        report["waiting"] += 1
                        continue
                    if not project:
                        if "missing" not in row:
                            row["missing"] = now
                            save()
                        if now - row["missing"] < GRACE:
                            report["waiting"] += 1
                            continue
                if apply:
                    await park(state, db, token, row, save)
                if project:
                    moved.add(token)
                report["renamed" if project else "archived"] += 1

        graphs = sync.graphs()
        banks, _, labels = await bank_inventory(db)
        reserved = {r["path"]: t for t, r in entries.items() if r["phase"] != "archived"}
        for token, project in projects.items():
            with sync.individual(failures):
                row = entries.get(token)
                if reserved.get(str(project.path), token) != token:
                    continue
                if row and row["phase"] == "live":
                    if row["path"] != str(project.path):
                        continue
                    require(agent_id(project) == row["agent"] and row["bank"] in banks)
                    require(labels.get(row["bank"]) == row["label"])
                    if project.git != row["git"]:
                        if apply:
                            list(sync.agent_memory([project], True))
                            row["git"] = project.git
                            save()
                        report["repaired"] += 1
                    current = graph_name(graphs, project)
                    if not current:
                        if apply:
                            verify_project(project, token)
                            row["graph"] = restore_graph(state, row, project)
                            save()
                        report["repaired"] += 1
                    elif current != row["graph"]:
                        row["graph"] = current
                        save()
                    continue
                if row and (row["phase"] == "parking" or
                            (row["phase"] == "binding" and row["path"] != str(project.path))):
                    continue
                if not row:
                    report["added"] += 1
                    row = entries[token] = {}
                elif row["phase"] == "archived" and token not in moved:
                    report["restored"] += 1
                if apply:
                    row.update(phase="binding", path=str(project.path), git=project.git)
                    save()
                    await bind(state, db, token, row, project, save)
    finally:
        if db is not None:
            await db.close()
    report["errors"] = {kind: failures.count(kind) for kind in set(failures)}
    print(json.dumps(report))
    return int(bool(failures))
