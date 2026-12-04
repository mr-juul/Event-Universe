"""Event sources. The ingestion engine depends only on `base`; implementations are looked up here."""
from __future__ import annotations

import sqlite3
from functools import partial
from typing import Callable

from .base import EventSource


def available_sources(conn: sqlite3.Connection | None = None) -> dict[str, Callable[[], EventSource]]:
    """Built-in scrapers, plus (given a database) the active web sources the agents or the owner added."""
    from .huset import HusetSource
    from .parken import ParkenSource
    from .teater_hund import TeaterHundSource
    from .vega import VegaSource

    found: dict[str, Callable[[], EventSource]] = {
        cls.info.source_id: cls for cls in (VegaSource, ParkenSource, TeaterHundSource, HusetSource)}
    if conn is not None:
        from .generic import GenericWebSource
        for config in web_source_configs(conn):
            found.setdefault(config.source_id, partial(GenericWebSource, config))
    return found


def web_source_configs(conn: sqlite3.Connection, statuses: tuple[str, ...] = ("active",)) -> list:
    from .generic import WebSourceConfig
    try:
        rows = conn.execute(
            f"SELECT w.*, s.name, s.kind, s.trust_rank FROM web_sources w JOIN event_sources s ON "
            f"s.source_id = w.source_id WHERE w.status IN ({','.join('?' * len(statuses))}) ORDER BY w.source_id",
            statuses).fetchall()
    except sqlite3.OperationalError:  # database not migrated yet
        return []
    return [WebSourceConfig(r["source_id"], r["name"], r["start_url"], r["method"], r["city"], r["kind"],
                            r["trust_rank"]) for r in rows]
