"""Optional, rebuildable SQLite retrieval with local character-vector ranking."""

from collections import Counter
import math
import sqlite3
import json

from .context import search, terms, visible
from .storage import Error, checked_text, digest, read
from .workflow import applies


def load_vector(path):
    return validate_vector(json.loads(read(path, 65536)))


def validate_vector(row):
    model = checked_text(row["model"], 200)
    values = row["values"]
    if (not model or not isinstance(values, list) or not 1 <= len(values) <= 4096 or
            any(type(v) not in {int, float} or not math.isfinite(v) or abs(v) > 1e100 for v in values) or
            not any(values)):
        raise Error("Provide a named embedding model and a nonzero finite vector.")
    metadata = {field: checked_text(row[field], 200)
                for field in ("version", "preprocessing") if field in row}
    if "dimensions" in row and row["dimensions"] != len(values):
        raise Error("Embedding dimensions disagree with the vector.")
    return {"model": model, "values": values, "dimensions": len(values), **metadata}


def semantic_search(ws, query, limit, *, task_id=None):
    if not 1 <= limit <= 50:
        raise Error("Search limit must be 1–50.")
    values = query["values"]
    denominator = math.hypot(*values)
    hits = []
    for row in ws.records("knowledge"):
        embedding = row.get("embedding")
        if (row.get("status") not in {"active", "verified"} or not embedding or
                (task_id is not None and not applies(row, task_id)) or
                embedding["model"] != query["model"] or len(embedding["values"]) != len(values) or
                any(embedding.get(field) != query.get(field) for field in ("version", "preprocessing"))):
            continue
        other = embedding["values"]
        norm = math.hypot(*other)
        if norm:
            score = sum(a / denominator * (b / norm) for a, b in zip(values, other))
            hits.append({"kind": "knowledge", "id": row["id"], "score": score, "text": row["text"][:800],
                         "status": row.get("status"),
                         "tasks": row.get("tasks", []),
                         "stale": any(ws.stale(ref) for ref in row.get("refs", []))})
    return sorted(hits, key=lambda hit: (-hit["score"], hit["id"]))[:limit]


def gram_vector(text):
    vector = Counter()
    for word in terms(text):
        text = "^" + word + "$"
        vector.update(text[i:i + 3] for i in range(len(text) - 2))
    return vector


def cosine(left, right):
    dot = sum(count * right.get(token, 0) for token, count in left.items())
    norm = math.sqrt(sum(v * v for v in left.values()) * sum(v * v for v in right.values()))
    return dot / norm if norm else 0.0


def indexed_search(ws, query, limit=8, fuzzy=False, *, task_id=None, persistent=True):
    keywords = terms(query)
    checked_text(query, 2000)
    if not keywords or not 1 <= limit <= 50:
        raise Error("Search requires terms and a limit between 1 and 50.")
    path = ws.path("index.sqlite") if persistent else ":memory:"
    ws.protect()
    # Close the database explicitly on Windows so the index is always removable.
    connection = sqlite3.connect(path, timeout=5)
    try:
        if not persistent:
            connection.execute("PRAGMA temp_store=MEMORY")
        connection.execute("CREATE TABLE IF NOT EXISTS documents (uid TEXT PRIMARY KEY, sha TEXT NOT NULL)")
        connection.execute("CREATE VIRTUAL TABLE IF NOT EXISTS texts USING fts5(uid UNINDEXED, body)")
        with connection:
            inventory = dict(connection.execute("SELECT uid, sha FROM documents"))
            records = {}
            eligible = set()
            for kind in ("decisions", "knowledge", "specs"):
                for row in ws.records(kind):
                    if not visible(row):
                        continue
                    uid = f"{kind}/{row['id']}"
                    records[uid] = row
                    if task_id is None or applies(row, task_id):
                        eligible.add(uid)
                    body = checked_text((row.get("title", "") + " " + row["text"]).strip())
                    checksum = digest(body.encode())
                    if inventory.get(uid) == checksum:
                        continue
                    connection.execute("DELETE FROM texts WHERE uid=?", (uid,))
                    connection.execute("INSERT INTO texts VALUES (?, ?)", (uid, body))
                    connection.execute("INSERT OR REPLACE INTO documents VALUES (?, ?)", (uid, checksum))
            for uid in inventory.keys() - records.keys():
                connection.execute("DELETE FROM texts WHERE uid=?", (uid,))
                connection.execute("DELETE FROM documents WHERE uid=?", (uid,))
        if fuzzy:
            query_vector = gram_vector(query)
            ranked = [(uid, body, cosine(query_vector, gram_vector(body)))
                      for uid, body in connection.execute("SELECT uid, body FROM texts") if uid in eligible]
            hits = sorted((hit for hit in ranked if hit[2] > 0), key=lambda hit: (-hit[2], hit[0]))[:limit]
        else:
            expression = " OR ".join(f'"{word}"' for word in sorted(keywords))
            hits = connection.execute("SELECT uid, body, bm25(texts) FROM texts WHERE texts MATCH ? "
                                      "ORDER BY bm25(texts), uid", (expression,))
        results = []
        for uid, body, score in hits:
            if uid not in eligible:
                continue
            kind, identifier = uid.split("/", 1)
            record = records[uid]
            results.append({"kind": kind, "id": identifier, "text": body[:800], "score": score,
                            "status": record.get("status"), "tasks": record.get("tasks", []),
                            "stale": any(ws.stale(ref) for ref in record.get("refs", []))})
            if len(results) == limit:
                break
        return results
    except sqlite3.Error as exc:
        raise Error("The optional FTS5 index is unavailable. Use base search or move the index before rebuilding.") from exc
    finally:
        connection.close()


def lookup(ws, query, *, mode="base", historical=False, limit=8, task=None,
           vector=None, persistent=True):
    checked_text(query, 2000)
    if not terms(query) or type(limit) is not int or not 1 <= limit <= 50:
        raise Error("Search requires terms and a limit between 1 and 50.")
    if mode not in {"base", "fts", "fuzzy", "semantic"}:
        raise Error("Unknown search mode.")
    if historical and mode != "base":
        raise Error("Historical search uses the base mode.")
    selected = ws.record("tasks", task)["id"] if task is not None else None
    fallback = None
    if mode == "semantic":
        if vector is not None:
            hits = semantic_search(ws, vector, limit, task_id=selected)
            if hits:
                return hits, mode, None
        fallback = "No compatible vectors are available. Using base search."
    elif mode in {"fts", "fuzzy"}:
        try:
            hits = indexed_search(ws, query, limit, fuzzy=mode == "fuzzy",
                                  task_id=selected, persistent=persistent)
            return hits, mode, None
        except (OSError, sqlite3.Error, Error):
            fallback = "The local index is unavailable. Using base search."
    return search(ws, query, historical=historical, limit=limit, task_id=selected), "base", fallback


def bound_hits(hits, budget):
    if type(budget) is not int or not 512 <= budget <= 100000:
        raise Error("Search result budget must be 512–100000 Unicode characters.")
    size = 2
    selected = []
    for hit in hits:
        length = len(json.dumps(hit, ensure_ascii=False)) + (2 if selected else 0)
        if size + length > budget:
            break
        size += length
        selected.append(hit)
    return selected, len(selected) < len(hits)
