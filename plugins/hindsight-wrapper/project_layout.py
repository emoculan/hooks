"""One-shot, offline project migration for local Hindsight 1.3.2 / PostgreSQL."""
import argparse
from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import re

from memory_api_session import (SCAN_SECTIONS, canonical_project, format_record,
                                record_slug, session_address, storage_root)


def require(test, message):
    if not test:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def normalize_scan(source, project, key):
    fields = defaultdict(list)
    names = (
        ("Amaç", "Amaç"), ("Mimari", "Mimari"), ("Araç zinciri", "Mimari"),
        ("Giriş noktaları", "Giriş noktaları"), ("Çalıştırma", "Çalıştırma"),
        ("Test", "Test/kalite"), ("Kontroller/kararlar", "Önemli kararlar"),
        ("Önemli kararlar", "Önemli kararlar"), ("Açık işler", "Açık işler/riskler"),
        ("Riskler/tuzaklar", "Tuzaklar"), ("Tuzaklar", "Tuzaklar"),
    )
    lines = source.strip().splitlines()
    require(lines[0].split(" — ")[0] == "Proje: " + project.name, "Scan root mismatch")
    for line in lines[1:]:
        if not line.strip():
            continue
        label, sep, value = line.partition(":")
        section = next((to for prefix, to in names if label.startswith(prefix)), None)
        require(section and sep and value.strip(), "Unknown scan heading")
        fields[section].append(value.strip() if label == section else line)
        if label in ("Çalıştırma/test", "Çalıştırma/doğrulama", "Kontroller/kararlar"):
            fields["Test/kalite"].append("Kaynakta " + section + " bölümünde birlikte verilmiş.")
    summary = "\n".join(f"{s}: {' '.join(fields[s]) or 'Önceki taramada ayrı olarak belirtilmemiş.'}"
                        for s in SCAN_SECTIONS)
    return format_record({"content": summary, "context": key}, project)


# Only controlled vocabulary goes into the index of a transcript.
TOPICS = {
    "Android": r"\bandroid\b|gradle|apk|kotlin", "Compose": r"\bcompose\b",
    "çeviri": r"çeviri|translat", "ses": r"\baudio\b|mikrofon|speech|microphone",
    "arayüz": r"tasarım|arayüz|layout|\bUI\b", "bellek": r"memory|hindsight|belle[kğ]",
    "kancalar": r"\bhooks?\b|kanca", "model seçimi": r"model selection|model seç|provider",
    "oturum": r"session|oturum", "veritabanı": r"postgres|sqlite|supabase|veritaban",
    "harita": r"\bmap\b|harita", "bildirimler": r"notification|bildirim",
    "ödeme": r"premium|billing|purchase", "paketleme": r"package|paket|bundle",
    "görseller": r"görsel|image|render|blender", "animasyon": r"animat|animasyon",
    "derleme": r"\bbuild\b|derle", "testler": r"\btests?\b|doğrula|verification",
    "sürüm yönetimi": r"\bgit\b|commit|branch", "belgeler": r"belgele|documentation|readme",
}


def historical(project, key, source, context, day, facts):
    if key.startswith("project-scan-"):
        return normalize_scan(source, project, key)
    if key.startswith("session-agent-"):
        return format_record({"content": source, "context": context}, project)
    if key.startswith(("conversation:", "history-")):
        corpus = "\n".join(facts) or source
        counts = [(len(re.findall(pattern, corpus, re.I)), topic) for topic, pattern in TOPICS.items()]
        topics = [name for n, name in sorted(counts, reverse=True) if n][:5]
        title = "Oturum" + (" — " + ", ".join(topics[:3]) if topics else "")
        groups = (
            ("Mimari", {"Android", "Compose", "veritabanı", "kancalar", "bellek"}),
            ("Çalıştırma", {"paketleme", "derleme"}),
            ("Test/kalite", {"testler"}),
        )
        summary = ""
        for label, subjects in groups:
            related = [topic for topic in topics if topic in subjects]
            if related:
                summary += f"{label}: Oturumda geçen konular — {', '.join(related)}.\n"
        summary += f"Bulgu: {len(facts)} kaynak kaydı."
        if topics:
            summary += " Konu dizini — " + ", ".join(topics) + "."
        summary += " Ayrıntılar Memories ve Chunks sekmelerinde."
    else:
        marker = re.match(r"(?:New initiative|Update to an existing initiative): (.+?)\.(?: |$)", source)
        title = (("Çalışma — " + marker[1][:120]) if marker else
                 ("Düzeltme — " if key.startswith("correction-") else "") +
                 re.sub("-[0-9a-f]{12,}$", "", key.removeprefix("correction-")).replace("-", " "))
        summary = "Bulgu: " + " ".join(source.split())
    suffix = digest(key + "\0" + source)[:16]
    content = f"Proje: {project.name} — kök: .\nKonu: {day} · {title}\n{summary}"
    return {"content": content, "document_id": f"project-note-{record_slug(project.name)}-{day}-{record_slug(title)}-{suffix}"}


def assignments(plan, actual):
    root = Path(plan["root"]).resolve(strict=True)
    env = {"HINDSIGHT_PROJECT_COLLECTION": str(root), "HINDSIGHT_APPROVED_DIRS": str(root)}
    require(root.is_dir() and root != Path("/"), "Invalid collection")
    mapping, retired = {}, set(plan["retire"])
    names, addresses = set(), set()
    for old, rel in plan["projects"].items():
        path = (root / rel).resolve(strict=True)
        require(str(path.relative_to(root)) == rel and canonical_project(str(path), env) == path
                and storage_root(path, env) == path, "Project is not a canonical root")
        require(old == "coding-agent::" + path.name, "Legacy owner mismatch")
        name = root.name if rel == "." else rel.replace("/", ".")
        require(re.fullmatch(r"[A-Za-z0-9.-]+", name) and name not in names, "Alias collision")
        address = session_address(path)
        require(address not in addresses, "Project collision")
        names.add(name)
        addresses.add(address)
        mapping[old] = (path, name, address)
    for old, rel in plan["retire"].items():
        if rel is None:
            require(re.fullmatch(r"hv-verify-[0-9a-f]{10}", old), "Unexpected fixture")
            continue
        require(old == "coding-agent::" + rel and Path(rel).name == rel and rel not in ("", ".", ".."),
                "Unexpected retirement")
        try:
            (root / rel).lstat()
        except FileNotFoundError:
            continue
        raise ValueError("Retirement path has returned")
    require(not set(mapping) & retired and not names & actual, "Bank collision")
    require(set(mapping) <= actual <= set(mapping) | retired | addresses, "Inventory changed")
    return mapping, retired & actual


def check(cur, query, values=()):
    cur.execute(query, values)
    return cur.fetchone()[0]


def stable(cur, retired):
    """Compare immutable payloads, vector coordinates, edge endpoints and history."""
    out = {}
    for table, exclude in {
        "memory_units": ["document_id", "chunk_id", "bank_id"], "memory_links": ["bank_id"],
        "chunks": ["document_id", "chunk_id", "bank_id"], "entities": ["bank_id"],
        "mental_models": [], "mental_model_history": [], "knowledge_pages": [],
        "observation_history": [], "llm_requests": ["bank_id"],
        "async_operations": ["task_payload", "result_metadata"],
    }.items():
        cur.execute(f"""SELECT count(*),md5(string_agg(h,'' ORDER BY h)) FROM
            (SELECT md5((to_jsonb(t) - %s::text[])::text) AS h FROM {table} t
             WHERE bank_id IS NULL OR NOT (bank_id = ANY(%s))) s""", (exclude, list(retired)))
        out[table] = cur.fetchone()
    for table, left_table, left_key, right_key in (
        ("unit_entities", "memory_units", "unit_id", "entity_id"),
        ("entity_cooccurrences", "entities", "entity_id_1", "entity_id_2"),
    ):
        cur.execute(f"""SELECT count(*),md5(string_agg(md5(t::text),'' ORDER BY t.{left_key},t.{right_key})),
                               count(*) FILTER (WHERE a.bank_id IS DISTINCT FROM b.bank_id)
                        FROM {table} t LEFT JOIN {left_table} a ON t.{left_key}=a.id
                        LEFT JOIN entities b ON t.{right_key}=b.id
                        WHERE NOT (a.bank_id = ANY(%s) AND b.bank_id = ANY(%s))""",
                    (list(retired), list(retired)))
        count, checksum, cross = cur.fetchone()
        require(not cross, "Cross-bank entity relationship")
        out[table] = (count, checksum)
    return out


def check_indexes(cur, banks):
    for bank in banks:
        cur.execute("""SELECT count(*) FROM pg_indexes i JOIN banks b
                    ON right(i.indexname,16)=left(replace(b.internal_id::text,'-',''),16)
                    JOIN pg_index p ON p.indexrelid=i.indexname::regclass
                    WHERE b.bank_id=%s AND i.schemaname='public'
                    AND i.indexname LIKE 'idx_mu_emb_%%' AND p.indisvalid
                    AND position(quote_literal(b.bank_id) in i.indexdef)>0""", (bank,))
        require(cur.fetchone()[0] == 3, "Unexpected vector index coverage")


def move_docs(cur, mapping):
    from hindsight_api.engine.chunk_ids import build_chunk_id
    changed = scans = 0
    for target, (path, alias, address) in mapping.items():
        cur.execute("""SELECT bank_id,id,original_text,retain_params->>'context',
                       (created_at AT TIME ZONE 'Europe/Istanbul')::date,content_hash
                       FROM documents WHERE bank_id IN (%s,%s) ORDER BY id""", (target, address))
        for bank, key, raw, context, day, old_hash in cur.fetchall():
            require(digest(raw) == old_hash, "Source digest mismatch")
            cur.execute("SELECT text FROM memory_units WHERE bank_id=%s AND document_id=%s ORDER BY id", (bank,key))
            record = historical(path, key, raw, context, day, [x[0] for x in cur.fetchall()])
            doc, text = record["document_id"], record["content"]
            scans += int(doc.startswith("project-scan-"))
            cur.execute("INSERT INTO project_archive.mapping VALUES(%s,%s,%s,%s,%s)",
                        (bank,key,target,doc,digest(text)))
            if (target, doc) == (bank, key):
                if text != raw:
                    cur.execute("UPDATE documents SET original_text=%s,content_hash=%s WHERE bank_id=%s AND id=%s",
                                (text,digest(text),bank,key))
                    changed += 1
                continue
            # Insert new parents first. Non-deferrable FK and unique constraints
            # remain enabled for every statement. Preserve all source timestamps.
            cur.execute("""INSERT INTO documents (id,bank_id,original_text,content_hash,created_at,updated_at,
                        tags,retain_params,file_storage_key,file_original_name,file_content_type)
                        SELECT %s,%s,%s,%s,created_at,updated_at,tags,retain_params,
                        file_storage_key,file_original_name,file_content_type
                        FROM documents WHERE bank_id=%s AND id=%s""", (doc,target,text,digest(text),bank,key))
            cur.execute("SELECT chunk_id,chunk_index FROM chunks WHERE bank_id=%s AND document_id=%s", (bank,key))
            for old_chunk, index in cur.fetchall():
                new_chunk = build_chunk_id(target,doc,index)
                cur.execute("""INSERT INTO chunks(chunk_id,document_id,bank_id,chunk_text,chunk_index,created_at,content_hash)
                            SELECT %s,%s,%s,chunk_text,chunk_index,created_at,content_hash
                            FROM chunks WHERE chunk_id=%s""", (new_chunk,doc,target,old_chunk))
                cur.execute("""UPDATE memory_units SET bank_id=%s, document_id=%s,chunk_id=%s
                            WHERE bank_id=%s AND document_id=%s AND chunk_id=%s""",
                            (target,doc,new_chunk,bank,key,old_chunk))
            cur.execute("""UPDATE memory_units SET bank_id=%s, document_id=%s
                        WHERE bank_id=%s AND document_id=%s AND chunk_id IS NULL""", (target,doc,bank,key))
            require(not check(cur, "SELECT count(*) FROM memory_units WHERE bank_id=%s AND document_id=%s",
                              (bank,key)), "Incomplete reference migration")
            cur.execute("DELETE FROM documents WHERE bank_id=%s AND id=%s", (bank,key))
            changed += 1
        cur.execute("UPDATE banks SET name=%s WHERE bank_id=%s", (alias,target))
    return changed, scans


def relink_history(cur):
    from psycopg2.extras import Json
    cur.execute("SELECT old_bank,old_id,new_id FROM project_archive.mapping WHERE old_id<>new_id")
    replacements = {(b,k):v for b,k,v in cur.fetchall()}

    def relink(obj, bank):
        if isinstance(obj, list):
            return [relink(item,bank) for item in obj]
        if isinstance(obj, dict):
            return {k: replacements.get((bank,v),v) if k == "document_id" and isinstance(v,str)
                    else relink(v,bank) for k,v in obj.items()}
        return obj
    cur.execute("SELECT operation_id,bank_id,task_payload,result_metadata FROM async_operations")
    for op, bank, payload, meta in cur.fetchall():
        for field, value in (("task_payload",payload),("result_metadata",meta)):
            new = relink(value,bank)
            if new != value:
                cur.execute(f"UPDATE async_operations SET {field}=%s WHERE operation_id=%s", (Json(new),op))


def verify(cur, mapping):
    check_indexes(cur, mapping)
    cur.execute("SELECT alias,bank_id,is_primary FROM bank_aliases")
    require(set(cur.fetchall()) == {(key,b,primary) for b,(_,name,address) in mapping.items()
                                    for key,primary in ((name,True),(address,False))}, "Alias mismatch")
    require(not check(cur, """SELECT count(*) FROM project_archive.mapping m LEFT JOIN documents d
          ON d.bank_id=m.new_bank AND d.id=m.new_id WHERE d.id IS NULL OR d.content_hash<>m.hash
          OR encode(sha256(convert_to(d.original_text,'UTF8')),'hex')<>m.hash"""), "Document mismatch")
    require(not check(cur, """SELECT count(*) FROM memory_units m JOIN chunks c ON m.chunk_id=c.chunk_id
                             WHERE (m.bank_id,m.document_id) IS DISTINCT FROM (c.bank_id,c.document_id)"""),
            "Mismatched source references")
    require(not check(cur, """SELECT count(*) FROM memory_links l JOIN memory_units a ON a.id=l.from_unit_id
            JOIN memory_units b ON b.id=l.to_unit_id WHERE a.bank_id<>b.bank_id OR a.bank_id<>l.bank_id"""),
            "Mismatched graph")


def migrate(cur, plan):
    from psycopg2 import sql
    cur.execute("SET LOCAL lock_timeout='5s'")
    cur.execute("""SELECT DISTINCT table_name FROM information_schema.columns WHERE table_schema='public'
                   AND column_name='bank_id' ORDER BY 1""")
    tables = [row[0] for row in cur.fetchall()]
    for t in tables + ["unit_entities", "entity_cooccurrences"]:
        cur.execute(sql.SQL("LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE").format(sql.Identifier(t)))
    cur.execute("SELECT bank_id FROM banks")
    actual = {row[0] for row in cur.fetchall()}
    mapping, retired = assignments(plan, actual)
    sources = actual - set(mapping) - retired
    if check(cur, "SELECT to_regclass('project_archive.mapping')"):
        require(not retired and not sources, "Unexpected new legacy banks")
        verify(cur, mapping)
        print("No changes. Existing layout verified.")
        return
    require(actual == set(plan["inventory"]), "Bank inventory changed")
    require(not check(cur, "SELECT count(*) FROM async_operations WHERE status NOT IN ('completed','failed','cancelled')"),
            "Operations in progress")
    require(check(cur, """SELECT md5(string_agg(md5(row(d.*)::text),'' ORDER BY bank_id,id))
                          FROM documents d""") == plan["snapshot"], "Documents changed since backup")
    active = {"banks", "documents", "chunks", "memory_units", "memory_links", "entities", "async_operations",
              "bank_stats_cache", "llm_requests", "mental_models", "knowledge_pages", "observation_history",
              "mental_model_history"}
    for t in tables:
        if t not in active:
            require(not check(cur, sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(t))),
                    "Unsupported nonempty table: " + t)
        if t not in ("banks","documents","chunks","memory_units","memory_links","llm_requests","bank_stats_cache"):
            require(not check(cur, sql.SQL("SELECT count(*) FROM {} WHERE bank_id=ANY(%s)").format(sql.Identifier(t)),
                              (list(sources),)), "Unexpected relation in merge source: " + t)
    check_indexes(cur, actual)
    before = stable(cur, retired)
    cur.execute("CREATE SCHEMA project_archive")
    cur.execute("REVOKE ALL ON SCHEMA project_archive FROM PUBLIC")
    cur.execute("CREATE TABLE project_archive.banks AS TABLE banks")
    cur.execute("CREATE TABLE project_archive.documents AS SELECT * FROM documents WHERE NOT bank_id=ANY(%s)",
                (list(retired),))
    cur.execute("""CREATE TABLE project_archive.mapping (old_bank text,old_id text,new_bank text,new_id text,
                   hash text NOT NULL,PRIMARY KEY(old_bank,old_id),UNIQUE(new_bank,new_id))""")
    cur.execute("""CREATE TEMP TABLE original_refs ON COMMIT DROP AS
                   SELECT m.id,m.bank_id,m.document_id,c.chunk_index FROM memory_units m
                   LEFT JOIN chunks c ON c.chunk_id=m.chunk_id WHERE NOT m.bank_id=ANY(%s)""", (list(retired),))
    changed, scans = move_docs(cur, mapping)
    relink_history(cur)
    for target, (_,name,address) in mapping.items():
        for t in ("memory_links", "llm_requests"):
            cur.execute(f"UPDATE {t} SET bank_id=%s WHERE bank_id=%s", (target,address))
        require(not check(cur, "SELECT count(*) FROM memory_units WHERE bank_id=%s", (address,)), "Unmoved fact")
    # Delete only the explicitly retired namespaces. Non-FK tables are included.
    for t in ("memory_links","observation_history","memory_units","entities","llm_requests",
              "chunks","documents","async_operations"):
        cur.execute(f"DELETE FROM {t} WHERE bank_id=ANY(%s)", (list(retired),))
    cur.execute("DELETE FROM bank_stats_cache WHERE bank_id=ANY(%s)", (list(actual),))
    cur.execute("""SELECT indexname FROM pg_indexes i JOIN banks b ON
                right(i.indexname,16)=left(replace(b.internal_id::text,'-',''),16)
                WHERE schemaname='public' AND i.indexname LIKE 'idx_mu_emb_%%' AND b.bank_id=ANY(%s)""",
                (list(sources | retired),))
    for (index,) in cur.fetchall():
        cur.execute(sql.SQL("DROP INDEX {}").format(sql.Identifier(index)))
    cur.execute("DELETE FROM banks WHERE bank_id=ANY(%s)", (list(sources | retired),))
    for target, (_,name,address) in mapping.items():
        cur.execute("INSERT INTO bank_aliases(alias,bank_id,is_primary) VALUES(%s,%s,true),(%s,%s,false)",
                    (name,target,address,target))
    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
    verify(cur, mapping)
    for t in tables:
        require(not check(cur, sql.SQL("SELECT count(*) FROM {} WHERE bank_id=ANY(%s)").format(sql.Identifier(t)),
                          (list(sources | retired),)), "Dangling bank references: " + t)
    require(not check(cur, """SELECT count(*) FROM original_refs r JOIN project_archive.mapping a
            ON (a.old_bank,a.old_id)=(r.bank_id,r.document_id) LEFT JOIN memory_units m ON m.id=r.id
            LEFT JOIN chunks c ON c.chunk_id=m.chunk_id WHERE (m.bank_id,m.document_id,c.chunk_index)
            IS DISTINCT FROM (a.new_bank,a.new_id,r.chunk_index)"""), "Fact identity changed")
    require(stable(cur, set()) == before, "Payload or graph changed")
    n = check(cur, "SELECT count(*) FROM project_archive.mapping")
    require(n == check(cur, "SELECT count(*) FROM documents") ==
            check(cur, "SELECT count(*) FROM project_archive.documents"), "Document count changed")
    print(f"banks={len(mapping)} merged={len(sources)} retired={len(retired)} scans={scans} docs={n} changed={changed}")
    print("Verified payloads, source references, graph edges, aliases, indexes and history.",
          {k:v[0] for k,v in before.items()})


def verify_target(cur, database):
    """Check the server itself before executing any migration SQL."""
    cur.execute("""SELECT current_database(), current_user, inet_server_addr()::text,
                          inet_server_port(), current_setting('data_directory')""")
    db, user, host, port, directory = cur.fetchone()
    expected = Path.home() / ".pg0/instances/hindsight/data"
    require((db, user, host, port) == (database, "hindsight", "127.0.0.1", 5432)
            and Path(directory).resolve(strict=True) == expected, "Unexpected local cluster")


if __name__ == "__main__":
    import psycopg2
    parser = argparse.ArgumentParser()
    parser.add_argument("plan", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    spec = json.loads(args.plan.read_text())
    require(os.environ.get("PGHOST") == "127.0.0.1" and not os.getenv("PGHOSTADDR"), "Local pg0 required")
    db = os.environ["PGDATABASE"]
    require(db in (spec["trial"], "hindsight") and spec["trial"].startswith("hindsight_layout_check_"),
            "Unexpected database")
    signature = digest(args.plan.read_text() + Path(__file__).read_text() +
                       Path(__file__).with_name("memory_api_session.py").read_text())
    if args.apply and db == "hindsight":
        require((args.plan.parent/"rehearsed").read_text().strip() == signature,
                "Rehearse this plan first")
    require(not any(os.getenv(key) for key in ("PGSERVICE", "PGSERVICEFILE", "PGOPTIONS")),
            "Use a direct local connection")
    with psycopg2.connect(host="127.0.0.1", port=5432, user="hindsight", dbname=db,
                          connect_timeout=5, options="-c search_path=public") as conn:
        with conn.cursor() as cursor:
            verify_target(cursor, db)
            migrate(cursor, spec)
        if not args.apply:
            conn.rollback()
    if args.apply and db == spec["trial"]:
        (args.plan.parent/"rehearsed").write_text(signature)
    print("Committed" if args.apply else "Dry run rolled back")
