"""Reconcile local Coding project identities without generating notes or running a model."""
import argparse
import asyncio
from contextlib import closing, contextmanager
from dataclasses import dataclass
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import memory_api_session as api
sys.path.pop(0)

HOME = Path.home()
COLLECTION = HOME / "projects"
AGENT = HOME / ".codex/codex-agent-memory/bin/agent_memory.py"
DATA = HOME / ".codex/agent-memory"
CBM = HOME / ".local/lib/node_modules/codebase-memory-mcp/bin/codebase-memory-mcp"
SKIP = {"node_modules", "vendor", "dist", "build", "target", "__pycache__", "venv",
        "Pods", "DerivedData", "out", "coverage", "worktrees"}
ENV = {"HOME": str(HOME), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
       "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
       "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}


def require(ok):
    if not ok:
        raise ValueError("unverified state")


def registered_plain_marker(path):
    """An empty placeholder must never turn an unknown checkout into a plain project."""
    marker = path / ".git"
    if (path.parent != COLLECTION or marker.is_symlink() or not marker.is_dir()
            or next(marker.iterdir(), None) is not None):
        return False
    entries = api.project_registry({"HINDSIGHT_PROJECT_COLLECTION": str(COLLECTION)})
    row = entries.get(api.directory_id(path))
    return (isinstance(row, dict) and row.get("phase") == "live" and row.get("git") is False
            and row.get("path") == str(path))


@dataclass(frozen=True)
class Project:
    path: Path
    git: bool

    @property
    def key(self):
        return f"git:{self.path}/.git" if self.git else f"path:{self.path}"

    @property
    def address(self):
        return api.session_address(self.path)

    def validate(self):
        require(self.path.resolve(strict=True) == self.path and self.path.is_dir())
        marker = self.path / ".git"
        require(not marker.is_symlink())
        if not self.git and marker.exists():
            require(registered_plain_marker(self.path))
        if self.git:
            require(marker.is_dir())
            common = subprocess.check_output(
                ["/usr/bin/git", "-C", str(self.path), "rev-parse", "--path-format=absolute",
                 "--git-common-dir"], env=ENV, stderr=subprocess.DEVNULL, timeout=3, text=True)
            require(marker.is_dir() and Path(common.rstrip("\n")).resolve(strict=True) == marker)


def discover(root):
    """Independent repositories and populated top-level folders, never linked worktrees."""
    require(root.is_dir() and root.resolve() == root and not (root / ".git").exists())
    found = set()
    errors = []

    def walk(path, plain):
        try:
            with os.scandir(path) as stream:
                entries = list(stream)
            if any(e.name == ".git" for e in entries):
                # A gitfile (linked worktree or submodule) has no independent .git here.
                if (path / ".git").is_symlink() or not (path / ".git").is_dir():
                    return
                if not registered_plain_marker(path):
                    project = Project(path, True)
                    project.validate()
                    found.add(project)
                    plain = None
            for item in entries:
                name = item.name
                if name.startswith(".") or not name.isprintable() or item.is_symlink():
                    continue
                if item.is_dir(follow_symlinks=False):
                    if name not in SKIP and not name.endswith("-worktrees"):
                        child = path / name
                        walk(child, child if path == root else plain)
                elif plain and item.is_file(follow_symlinks=False) and not name.endswith(("~", ".tmp", ".part")):
                    found.add(Project(plain, False))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            errors.append(type(exc).__name__)

    walk(root, None)
    return sorted(found, key=lambda p: p.path), errors


def run_cli(argv, timeout=30):
    output = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, env=ENV,
                            cwd=HOME, check=True, timeout=timeout)
    return json.loads(output.stdout)


def agent_action(db, project):
    keys = (project.key, f"path:{project.path}", f"git:{project.path}/.git")
    rows = db.execute("""
        SELECT id, canonical_key FROM projects WHERE root_hint=? OR canonical_key IN (?, ?, ?)
        UNION ALL SELECT project_id, alias_key FROM project_aliases WHERE alias_key IN (?, ?, ?)
    """, (str(project.path), *keys, *keys)).fetchall()
    owners = {owner for owner, _ in rows}
    require(len(owners) <= 1)
    if not owners:
        return ["projects", "add", str(project.path)]
    if not any(key == project.key for _, key in rows):
        # git init in a previously registered plain folder keeps its UUID and all notes.
        return ["alias", "add", str(project.path), "--project", owners.pop()]
    return None


@contextmanager
def individual(failures):
    """A bad checkout must not prevent all later projects from registering."""
    try:
        yield
    except Exception as exc:
        if failures is None:
            raise
        failures.append(type(exc).__name__)


def agent_memory(projects, apply, failures=None):
    config = tomllib.loads((DATA / "config.toml").read_text())
    require(config["mode"] == "active" and not config.get("vault", {}).get("enabled"))
    require(Path(config.get("data_dir", DATA)).expanduser().resolve() == DATA)
    with closing(sqlite3.connect((DATA / "memory.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        require(not db.execute("SELECT 1 FROM scope_epochs WHERE scope_key='global' AND paused=1").fetchone())
        for project in projects:
            with individual(failures):
                action = agent_action(db, project)
                if action:
                    if apply:
                        project.validate()
                        result = run_cli(["/usr/bin/python3", "-IBS", str(AGENT), *action, "--json"])
                        require((result.get("allowed") or result.get("alias") == project.key)
                                and not agent_action(db, project))
                    yield project


def cbm(tool, *flags):
    value = run_cli([str(CBM), "cli", "--json", tool, *flags], timeout=600)
    require(value["isError"] is False)
    return value["structuredContent"]


def graphs():
    offset = 0
    result = {}
    while True:
        page = cbm("list_projects", "--format", "json", "--limit", "500", "--offset", str(offset))
        for entry in page["projects"]:
            require(entry["name"] not in result and Path(entry["root_path"]).is_absolute())
            # Do not follow a replacement symlink when checking a stale graph.
            result[entry["name"]] = Path(entry["root_path"])
        if not page["has_more"]:
            require(len(result) == page["total"])
            return result
        require(page["next_offset"] > offset)
        offset = page["next_offset"]


def label(project, base, used, graph=False):
    parts = project.path.relative_to(base).parts
    raw = parts[-1] if graph else ".".join(parts)
    slug = re.sub(r"[^a-zA-Z0-9_-]+" if graph else r"[^\w.-]+", "-", raw).strip("-_.")
    slug = slug.encode()[:80].decode(errors="ignore") or "project"
    if slug.casefold() in {name.casefold() for name in used}:
        slug += "-" + project.address.split("::")[1][:12]
    require(slug.casefold() not in {name.casefold() for name in used})
    return slug


def codebase(projects, apply, failures=None):
    known = graphs()
    for project in projects:
        with individual(failures):
            if project.path in known.values():
                continue
            name = label(project, COLLECTION, known, graph=True)
            if apply:
                project.validate()
                # Recheck in case the working agent has just started its own index.
                known = graphs()
                if project.path in known.values():
                    continue
                require(name not in known)
                cbm("index_repository", "--repo-path", str(project.path), "--name", name,
                    "--mode", "full", "--persistence", "false")
                known = graphs()
                require(list(known.values()).count(project.path) == 1)
            else:
                known[name] = project.path
            yield project


def collection_settings():
    env = (HOME / ".config/hindsight/env").read_text()
    settings = {}
    for line in env.splitlines():
        key, _, value = line.strip().removeprefix("export ").partition("=")
        settings[key] = value.strip().strip("'\"")
    return settings


def local_hindsight():
    require(str(COLLECTION) in api.configured_approved_dirs({}))
    settings = collection_settings()
    require(settings.get("HINDSIGHT_PROJECT_COLLECTION") == str(COLLECTION))
    require(settings.get("HINDSIGHT_NO_MEMORY", "").lower() not in ("true", "1"))
    with closing(http.client.HTTPConnection("127.0.0.1", 8888, timeout=4)) as client:
        client.request("GET", "/session-memory/v1/status")
        response = client.getresponse()
        require(response.status == 200 and response.getheader("x-hindsight-session-memory") == "no-llm-v1")
        health = json.load(response)
        require(health.get("status") == "healthy" and health.get("database") == "connected")


async def register_banks(db, projects, apply, failures=None):
    banks = dict(await db.fetch("SELECT bank_id, name FROM banks"))
    aliases = {alias: (bank, primary) for alias, bank, primary in
               await db.fetch("SELECT alias,bank_id,is_primary FROM bank_aliases")}
    primary = {bank for bank, active in aliases.values() if active}
    used = set(banks) | set(aliases) | set(filter(None, banks.values()))
    for project in projects:
        with individual(failures):
            address = project.address
            require(not (address in banks and address in aliases))
            bank = aliases.get(address, (address, False))[0]
            if bank in primary:
                continue
            # Only an exact project address may join an existing bank. Never guess by basename.
            legacy = "coding-agent::" + project.path.name
            require(bank in banks or legacy not in banks or len(project.path.relative_to(COLLECTION).parts) > 1
                    or any(alias.startswith("session-agent::") and target == legacy
                           for alias, (target, _) in aliases.items()))
            name = label(project, COLLECTION, used)
            if apply:
                project.validate()
                from hindsight_api.engine.db.ops_postgresql import PostgreSQLOps
                from hindsight_api.engine.retain import bank_utils
                bank_utils.validate_new_bank_id(name)
                async with db.transaction():
                    await db.execute("SET LOCAL lock_timeout='2s'")
                    await db.execute("LOCK TABLE banks, bank_aliases IN SHARE ROW EXCLUSIVE MODE")
                    if bank not in banks:
                        # The installed engine initializes its own indexes without a retain.
                        await bank_utils.create_bank_row_on_conn(db, bank, ops=PostgreSQLOps())
                    require(not await db.fetchval("SELECT 1 FROM banks WHERE bank_id=$1", name))
                    await db.execute("INSERT INTO bank_aliases(alias,bank_id,is_primary) VALUES($1,$2,true)",
                                     name, bank)
                    await db.execute("UPDATE banks SET name=$1 WHERE bank_id=$2 AND (name=bank_id OR name IS NULL OR name='')",
                                     name, bank)
            used.add(name)
            yield project


async def hindsight_db():
    import asyncpg
    local_hindsight()
    instance = HOME / ".pg0/instances/hindsight"
    info = json.loads((instance / "instance.json").read_text())
    require(info["username"] == info["database"] == "hindsight" and info["port"] == 5432
            and Path(info["data_dir"]).resolve() == instance / "data")
    db = await asyncpg.connect(host="127.0.0.1", port=5432, user="hindsight", database="hindsight",
                               password=info["password"], timeout=5, command_timeout=15,
                               server_settings={"search_path": "public"})
    try:
        require(Path(await db.fetchval("SHOW data_directory")).resolve() == instance / "data")
        return db
    except Exception:
        await db.close()
        raise


async def hindsight(projects, apply, failures=None):
    db = await hindsight_db()
    try:
        return len([p async for p in register_banks(db, projects, apply, failures)])
    finally:
        await db.close()


def sync(apply):
    projects, errors = discover(COLLECTION)
    report = {"apply": apply, "projects": len(projects), "scan_errors": len(errors)}
    for name, action in (("agent_memory", agent_memory), ("hindsight", hindsight), ("codebase", codebase)):
        failures = []
        try:
            if name == "hindsight":
                report[name] = asyncio.run(action(projects, apply, failures))
            else:
                report[name] = sum(1 for _ in action(projects, apply, failures))
        except Exception as exc:
            # Each backend retries independently. Keep paths, content and credentials out of the journal.
            report[name] = type(exc).__name__
            errors.append(name)
        if failures:
            report[name + "_errors"] = {kind: failures.count(kind) for kind in set(failures)}
            errors.extend(failures)
    print(json.dumps(report))
    return int(bool(errors))


def main():
    global COLLECTION
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Apply verified identity changes; default is count only.")
    parser.add_argument("--initialize", action="store_true", help="Adopt an already matched inventory once.")
    args = parser.parse_args()
    os.umask(0o077)
    if os.getenv("HINDSIGHT_NO_MEMORY", "").lower() in ("1", "true"):
        return 0
    os.environ.clear()
    os.environ.update(ENV)
    api.sanitize_environment(os.environ)
    state = HOME / ".local/state/coding-project-sync"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chdir(state)
    with (state / "sync.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('{"busy": true}')
            return 0
        sys.modules.setdefault("project_sync", sys.modules[__name__])
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from project_lifecycle import reconcile
        try:
            COLLECTION = Path(collection_settings()["HINDSIGHT_PROJECT_COLLECTION"])
            require(COLLECTION.is_absolute() and COLLECTION != Path("/")
                    and str(COLLECTION) in api.configured_approved_dirs({}))
            return asyncio.run(reconcile(state, args.apply, args.initialize))
        except Exception as exc:
            print(json.dumps({"blocked": type(exc).__name__}))
            return 1


if __name__ == "__main__":
    sys.exit(main())
