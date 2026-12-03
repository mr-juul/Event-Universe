"""Structured, provenance-carrying agent knowledge. Not conversational memory, and never instructions."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from ..db import iso, transaction, utc_now

KINDS = ("source_reliability", "venue", "event_relation", "editorial_decision", "rejected_content",
         "editorial_insight", "operational_summary", "trend")


class KnowledgeError(ValueError):
    pass


class KnowledgeStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def add(self, kind: str, subject_key: str, content: dict, *, provenance: dict, agent_id: str,
            ttl: timedelta | None = None, now: datetime | None = None, replace: bool = True) -> int:
        if kind not in KINDS:
            raise KnowledgeError(f"unknown knowledge kind {kind!r}")
        if not provenance:
            raise KnowledgeError("knowledge requires provenance")
        forbidden = {"instructions", "policy", "permissions", "prompt"}
        if forbidden & {k.lower() for k in content}:
            raise KnowledgeError("knowledge cannot carry instructions, policies or permissions")
        now_dt = now or utc_now()
        with transaction(self.conn):
            current = self.conn.execute(
                "SELECT knowledge_id, content_json FROM knowledge WHERE kind = ? AND subject_key = ? "
                "AND superseded_at IS NULL AND (expires_at IS NULL OR expires_at > ?) ORDER BY knowledge_id DESC LIMIT 1",
                (kind, subject_key, iso(now_dt))).fetchone()
            body = json.dumps(content, ensure_ascii=False, sort_keys=True, default=str)
            if current is not None and current["content_json"] == body:
                return current["knowledge_id"]
            if replace:
                self.conn.execute("UPDATE knowledge SET superseded_at = ? WHERE kind = ? AND subject_key = ? "
                                  "AND superseded_at IS NULL", (iso(now_dt), kind, subject_key))
            cursor = self.conn.execute(
                "INSERT INTO knowledge(kind, subject_key, content_json, provenance_json, agent_id, created_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (kind, subject_key, body, json.dumps(provenance, sort_keys=True, default=str), agent_id, iso(now_dt),
                 iso(now_dt + ttl) if ttl else None))
            return cursor.lastrowid

    def get(self, kind: str, subject_key: str, *, now: datetime | None = None) -> dict | None:
        """Only current, unexpired knowledge is returned; outdated entries must be re-derived."""
        row = self.conn.execute(
            "SELECT * FROM knowledge WHERE kind = ? AND subject_key = ? AND superseded_at IS NULL "
            "AND (expires_at IS NULL OR expires_at > ?) ORDER BY knowledge_id DESC LIMIT 1",
            (kind, subject_key, iso(now or utc_now()))).fetchone()
        return self._row(row) if row else None

    def get_many(self, kind: str, subject_keys: list[str], *, now: datetime | None = None) -> list[dict]:
        """Current knowledge for exactly these subjects (no row limit, one query)."""
        rows = self.conn.execute(
            "SELECT k.* FROM knowledge k WHERE k.kind = ? AND k.subject_key IN (SELECT value FROM json_each(?)) AND "
            "k.superseded_at IS NULL AND (k.expires_at IS NULL OR k.expires_at > ?) ORDER BY k.knowledge_id DESC",
            (kind, json.dumps(sorted(set(subject_keys))), iso(now or utc_now()))).fetchall()
        seen, out = set(), []
        for row in rows:
            if row["subject_key"] not in seen:
                seen.add(row["subject_key"])
                out.append(self._row(row))
        return out

    def search(self, kind: str, prefix: str = "", *, now: datetime | None = None, limit: int = 200) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM knowledge WHERE kind = ? AND subject_key LIKE ? AND superseded_at IS NULL "
            "AND (expires_at IS NULL OR expires_at > ?) ORDER BY knowledge_id DESC LIMIT ?",
            (kind, prefix + "%", iso(now or utc_now()), limit)).fetchall()
        return [self._row(r) for r in rows]

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        data["content"] = json.loads(data.pop("content_json"))
        data["provenance"] = json.loads(data.pop("provenance_json"))
        return data
