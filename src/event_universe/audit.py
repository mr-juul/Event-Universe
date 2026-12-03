from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any, Mapping

from .db import iso, utc_now


def record(conn: sqlite3.Connection, actor: str, action: str, entity_type: str, entity_id: str,
           detail: Mapping[str, Any] | None = None, now: datetime | None = None) -> None:
    conn.execute(
        "INSERT INTO audit_log(occurred_at, actor, action, entity_type, entity_id, detail_json) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (iso(now or utc_now()), actor, action, entity_type, entity_id,
         json.dumps(dict(detail or {}), sort_keys=True, default=str)))
