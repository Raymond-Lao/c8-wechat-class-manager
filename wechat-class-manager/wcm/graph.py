"""Layer 3a — property-graph memory (SQLite, no server required).

The domain model from the challenge brief is a property graph:

    (Student)-[:SUBMITTED]->(Submission)-[:OF_CHALLENGE]->(Challenge)
    (Student)-[:SENT]->(Message)-[:TAGGED_WITH]->(Challenge)
    (Student)-[:ASKED]->(QAPair)<-[:ANSWERED]-(Student)
    (Student)-[:MENTORED]->(Student)          # inferred from Q&A
    (Student)-[:PROGRESSED_TO]->(Challenge)   # complete submission

Why SQLite instead of Neo4j?
----------------------------
A teacher's laptop has no Docker.  SQLite ships with Python, handles a whole
semester of a class group (10^4 nodes) in milliseconds, and keeps the whole memory in
one file that can be copied, backed up, or diffed.  The traversal API
(``neighbors``/``nodes_of_type``/``edges_from``) is deliberately Neo4j-shaped, so
swapping the backend later means re-implementing ``GraphStore``, nothing else.

Every write is an upsert, which is what makes the Layer 4 watcher idempotent: replay
the same message twice and the graph does not grow.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Sequence

from .config import Config
from .schema import Message, QAPair, Submission
from .util import ensure_dir, fmt_ts, get_logger, project_root

log = get_logger("wcm.graph")

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    id         TEXT PRIMARY KEY,
    type       TEXT NOT NULL,
    key        TEXT NOT NULL,
    props      TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_nodes_type_key ON nodes(type, key);
CREATE INDEX IF NOT EXISTS idx_nodes_type ON nodes(type);

CREATE TABLE IF NOT EXISTS edges (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    type       TEXT NOT NULL,
    src        TEXT NOT NULL,
    dst        TEXT NOT NULL,
    props      TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    UNIQUE(type, src, dst)
);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src, type);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst, type);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

FTS_SCHEMA = "CREATE VIRTUAL TABLE IF NOT EXISTS message_fts USING fts5(msg_id UNINDEXED, content);"

NODE_TYPES = ("Student", "Challenge", "Submission", "Message", "QAPair", "Report", "Alert")
EDGE_TYPES = (
    "SENT", "SUBMITTED", "OF_CHALLENGE", "TAGGED_WITH",
    "ASKED", "ANSWERED", "MENTORED", "PROGRESSED_TO",
)


def node_id(node_type: str, key: str) -> str:
    return f"{node_type.lower()}:{key}"


@dataclass
class Node:
    id: str
    type: str
    key: str
    props: dict
    created_at: str
    updated_at: str


class GraphStore:
    """A property graph with upsert semantics and Neo4j-style traversal helpers."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if not self.path.is_absolute():
            self.path = project_root() / self.path
        ensure_dir(self.path.parent)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.fts = False
        try:
            self.conn.executescript(FTS_SCHEMA)
            self.fts = True
        except sqlite3.OperationalError:  # pragma: no cover - build without FTS5
            log.warning("SQLite build has no FTS5; falling back to LIKE search")
        self.conn.commit()

    # -- writes ----------------------------------------------------------
    def upsert_node(self, node_type: str, key: str, props: dict | None = None) -> str:
        if node_type not in NODE_TYPES:
            raise ValueError(f"unknown node type {node_type!r}")
        nid = node_id(node_type, key)
        now = fmt_ts(datetime.now().astimezone())
        payload = json.dumps(props or {}, ensure_ascii=False, sort_keys=True)
        cur = self.conn.execute("SELECT props FROM nodes WHERE id = ?", (nid,))
        row = cur.fetchone()
        if row:
            merged = json.loads(row["props"])
            merged.update(props or {})
            self.conn.execute(
                "UPDATE nodes SET props = ?, updated_at = ? WHERE id = ?",
                (json.dumps(merged, ensure_ascii=False, sort_keys=True), now, nid),
            )
        else:
            self.conn.execute(
                "INSERT INTO nodes(id, type, key, props, created_at, updated_at) VALUES (?,?,?,?,?,?)",
                (nid, node_type, key, payload, now, now),
            )
        return nid

    def upsert_edge(self, edge_type: str, src: str, dst: str, props: dict | None = None) -> None:
        if edge_type not in EDGE_TYPES:
            raise ValueError(f"unknown edge type {edge_type!r}")
        now = fmt_ts(datetime.now().astimezone())
        self.conn.execute(
            "INSERT INTO edges(type, src, dst, props, created_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(type, src, dst) DO UPDATE SET props = excluded.props",
            (edge_type, src, dst, json.dumps(props or {}, ensure_ascii=False, sort_keys=True), now),
        )

    def index_message(self, msg_id: str, content: str) -> None:
        if not self.fts:
            return
        self.conn.execute("DELETE FROM message_fts WHERE msg_id = ?", (msg_id,))
        self.conn.execute("INSERT INTO message_fts(msg_id, content) VALUES (?,?)", (msg_id, content))

    def commit(self) -> None:
        self.conn.commit()

    # -- reads -----------------------------------------------------------
    def get_node(self, nid: str) -> Node | None:
        row = self.conn.execute("SELECT * FROM nodes WHERE id = ?", (nid,)).fetchone()
        return self._node(row) if row else None

    def nodes_of_type(self, node_type: str) -> list[Node]:
        rows = self.conn.execute("SELECT * FROM nodes WHERE type = ? ORDER BY key", (node_type,)).fetchall()
        return [self._node(row) for row in rows]

    def find_node(self, node_type: str, key: str) -> Node | None:
        row = self.conn.execute(
            "SELECT * FROM nodes WHERE type = ? AND key = ?", (node_type, key)
        ).fetchone()
        return self._node(row) if row else None

    def edges_from(self, src: str, edge_type: str | None = None) -> list[dict]:
        if edge_type:
            rows = self.conn.execute(
                "SELECT * FROM edges WHERE src = ? AND type = ?", (src, edge_type)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM edges WHERE src = ?", (src,)).fetchall()
        return [self._edge(row) for row in rows]

    def edges_to(self, dst: str, edge_type: str | None = None) -> list[dict]:
        if edge_type:
            rows = self.conn.execute(
                "SELECT * FROM edges WHERE dst = ? AND type = ?", (dst, edge_type)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM edges WHERE dst = ?", (dst,)).fetchall()
        return [self._edge(row) for row in rows]

    def neighbors(self, nid: str, edge_type: str | None = None, direction: str = "out") -> list[Node]:
        """Traverse one hop; ``direction`` is ``out``, ``in`` or ``both``."""
        ids: set[str] = set()
        if direction in ("out", "both"):
            ids.update(edge["dst"] for edge in self.edges_from(nid, edge_type))
        if direction in ("in", "both"):
            ids.update(edge["src"] for edge in self.edges_to(nid, edge_type))
        nodes = []
        for target in ids:
            node = self.get_node(target)
            if node:
                nodes.append(node)
        return sorted(nodes, key=lambda n: n.key)

    def search_messages(self, text: str, limit: int = 20) -> list[dict]:
        if not text:
            return []
        if self.fts:
            try:
                rows = self.conn.execute(
                    "SELECT msg_id FROM message_fts WHERE message_fts MATCH ? LIMIT ?",
                    (_fts_query(text), limit),
                ).fetchall()
                return [{"msg_id": row["msg_id"]} for row in rows]
            except sqlite3.OperationalError:
                pass
        rows = self.conn.execute(
            "SELECT id FROM nodes WHERE type = 'Message' AND props LIKE ? LIMIT ?",
            (f"%{text}%", limit),
        ).fetchall()
        return [{"msg_id": row["id"]} for row in rows]

    # -- meta / checkpoint ----------------------------------------------
    def get_meta(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_meta(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT INTO meta(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    # -- stats / export --------------------------------------------------
    def counts(self) -> dict:
        nodes = {row["type"]: row["n"] for row in self.conn.execute(
            "SELECT type, COUNT(*) AS n FROM nodes GROUP BY type").fetchall()}
        edges = {row["type"]: row["n"] for row in self.conn.execute(
            "SELECT type, COUNT(*) AS n FROM edges GROUP BY type").fetchall()}
        return {"nodes": nodes, "edges": edges,
                "total_nodes": sum(nodes.values()), "total_edges": sum(edges.values())}

    def export_json(self, path: str | Path) -> Path:
        payload = {
            "nodes": [
                {"id": n.id, "type": n.type, "key": n.key, "props": n.props}
                for n in self._all_nodes()
            ],
            "edges": [
                {"type": e["type"], "src": e["src"], "dst": e["dst"], "props": e["props"]}
                for e in self._all_edges()
            ],
        }
        target = Path(path)
        if not target.is_absolute():
            target = project_root() / target
        ensure_dir(target.parent)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return target

    def _all_nodes(self) -> list[Node]:
        rows = self.conn.execute("SELECT * FROM nodes ORDER BY id").fetchall()
        return [self._node(row) for row in rows]

    def _all_edges(self) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM edges ORDER BY id").fetchall()
        return [self._edge(row) for row in rows]

    @staticmethod
    def _node(row: sqlite3.Row) -> Node:
        return Node(row["id"], row["type"], row["key"], json.loads(row["props"]),
                    row["created_at"], row["updated_at"])

    @staticmethod
    def _edge(row: sqlite3.Row) -> dict:
        return {"type": row["type"], "src": row["src"], "dst": row["dst"],
                "props": json.loads(row["props"])}

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()

    def __enter__(self) -> "GraphStore":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _fts_query(text: str) -> str:
    """FTS5 MATCH syntax is picky; quote the phrase to avoid operator injection."""
    safe = text.replace('"', " ")
    return f'"{safe}"'


# ---------------------------------------------------------------------------
# Loader: domain objects -> graph
# ---------------------------------------------------------------------------
def build_graph(
    cfg: Config,
    messages: Sequence[Message],
    submissions: Sequence[Submission],
    qa_pairs: Sequence[QAPair] = (),
    path: str | Path = "data/graph.db",
    reset: bool = True,
) -> GraphStore:
    """Materialise the whole memory from the three Layer-2 outputs."""
    target = Path(path)
    if not target.is_absolute():
        target = project_root() / target
    if reset:
        # SQLite keeps -wal/-shm sidecars; deleting only the main file can resurrect
        # rows from a crashed connection (this burned us once — see AAR-W2).
        for candidate in (target, Path(str(target) + "-wal"), Path(str(target) + "-shm")):
            try:
                candidate.unlink()
            except FileNotFoundError:
                continue
            except OSError:
                log.debug("could not remove %s (in use); will wipe tables instead", candidate)
    store = GraphStore(target)
    if reset:
        # Belt and braces: whatever survived, start from an empty graph so that
        # "same input -> same graph" is a guarantee, not a hope.
        store.conn.executescript("DELETE FROM nodes; DELETE FROM edges; DELETE FROM meta;")
        store.commit()

    # Students + challenges
    for stu in cfg.students:
        store.upsert_node("Student", stu["wechat_id"], {
            "student_id": stu["student_id"],
            "nickname": stu["nickname"],
            "major": stu.get("major", ""),
            "skill_tags": stu.get("skill_tags", []),
            "enrollment_date": stu.get("enrollment_date"),
        })
    for cid in cfg.challenge_ids:
        ch = cfg.challenges["by_id"][cid]
        store.upsert_node("Challenge", cid, {
            "name_cn": ch["name_cn"],
            "name_en": ch["name_en"],
            "due_date": ch.get("due_date"),
            "level_target": ch.get("level_target"),
            "required_kinds": ch.get("required_kinds", []),
        })

    # Messages
    for msg in messages:
        mnode = store.upsert_node("Message", msg.msg_id, {
            "timestamp": fmt_ts(msg.timestamp),
            "type": msg.type,
            "intent": msg.intent,
            "content": msg.content[:280],
            "sender": msg.sender.nickname,
            "sender_id": msg.sender.wechat_id,
            "is_from_teacher": msg.is_from_teacher,
        })
        sender = store.find_node("Student", msg.sender.wechat_id)
        if sender:
            store.upsert_edge("SENT", sender.id, mnode, {
                "timestamp": fmt_ts(msg.timestamp), "intent": msg.intent})
        if msg.challenge_ref:
            store.upsert_edge("TAGGED_WITH", mnode, node_id("Challenge", msg.challenge_ref),
                              {"confidence": msg.confidence})
        store.index_message(msg.msg_id, msg.text)

    # Submissions
    for sub in submissions:
        snode = store.upsert_node("Submission", sub.submission_id, {
            "timestamp": fmt_ts(sub.timestamp),
            "status": sub.status,
            "complete": sub.complete,
            "present_kinds": sub.present_kinds,
            "missing_kinds": sub.missing_kinds,
            "files": [f.to_dict() for f in sub.files],
        })
        student = store.find_node("Student", _student_wechat(cfg, sub.student_id) or sub.student_id)
        if student:
            store.upsert_edge("SUBMITTED", student.id, snode, {"timestamp": fmt_ts(sub.timestamp)})
        store.upsert_edge("OF_CHALLENGE", snode, node_id("Challenge", sub.challenge_id),
                          {"complete": sub.complete})
        if student and sub.complete:
            store.upsert_edge("PROGRESSED_TO", student.id, node_id("Challenge", sub.challenge_id),
                              {"since": fmt_ts(sub.timestamp)})

    # Q&A pairs + mentoring edges
    for pair in qa_pairs:
        qnode = store.upsert_node("QAPair", pair.qa_id, {
            "question": pair.question[:200],
            "answer": pair.answer[:200],
            "topic_tags": pair.topic_tags,
            "quality_score": pair.quality_score,
            "challenge_ref": pair.challenge_ref,
            "asked_at": fmt_ts(pair.asked_at),
            "answerer": pair.answerer_name,
        })
        asker = store.find_node("Student", pair.asker_id)
        answerer = store.find_node("Student", pair.answerer_id)
        if asker:
            store.upsert_edge("ASKED", asker.id, qnode, {"timestamp": fmt_ts(pair.asked_at)})
        if answerer:
            store.upsert_edge("ANSWERED", answerer.id, qnode, {"timestamp": fmt_ts(pair.answered_at)})
            if asker and answerer.id != asker.id:
                store.upsert_edge("MENTORED", answerer.id, asker.id, {"qa_id": pair.qa_id})

    store.set_meta("built_at", fmt_ts(datetime.now().astimezone()))
    store.set_meta("message_count", len(messages))
    store.set_meta("submission_count", len(submissions))
    store.set_meta("qa_count", len(qa_pairs))
    store.commit()
    log.info("graph built: %s", store.counts())
    return store


def _student_wechat(cfg: Config, student_id: str) -> str | None:
    for stu in cfg.students:
        if stu["student_id"] == student_id:
            return stu["wechat_id"]
    return None
