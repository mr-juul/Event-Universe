"""The owner's changes to the orchestration: which steps a step waits for (steps waiting for the same steps start at
the same time), and how often and whether the periodic agents run. A step can never be made to start before the
steps whose output it needs (REQUIRED); everything else is the owner's choice. The defaults live in the orchestrator
(PLANS, PERIODIC, AUTOPILOT); nothing here changes which agent does a step."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from . import audit
from .db import iso, transaction, utc_now

# step -> steps it must always wait for (it reads their output or their stored results)
REQUIRED: dict[str, dict[str, set[str]]] = {
    "event_intake": {"assess": {"verify"}},
    "trend_scan": {"select": {"scan"}},
    "content_production": {"draft": {"research"}, "images": {"draft"}, "seo": {"draft"}, "geo": {"draft"},
                           "review": {"draft"}},
}
EDITABLE = ("content_production", "event_intake", "trend_scan")
TITLES = {"event_intake": "Nyt event", "trend_scan": "Daglig trendscanning", "content_production": "Artikelproduktion",
          "geo_distribution": "Geografi", "site_design": "Design", "data_stewardship": "Dataforvalter",
          "image_rights": "Billedrettigheder", "source_watch": "Kilde-vagt", "social_posting": "SoMe-opslag",
          "source_scouting": "Kilde-spejder", "operations_review": "Driftstjek"}


class WorkflowConfigError(ValueError):
    pass


def _plans():
    from .agents.orchestrator import PLANS
    return PLANS


def overrides(conn: sqlite3.Connection, workflow_type: str) -> dict[str, list[str]]:
    try:
        return {r[0]: json.loads(r[1]) for r in conn.execute(
            "SELECT step, depends_on_json FROM workflow_step_overrides WHERE workflow_type = ?", (workflow_type,))}
    except sqlite3.OperationalError:  # not migrated yet
        return {}


def plan_for(conn: sqlite3.Connection, workflow_type: str) -> list[tuple[str, str, str, list[str], str]]:
    """The workflow's steps with the owner's dependencies, in an order where every step follows what it waits for."""
    base = _plans()[workflow_type]
    changed = overrides(conn, workflow_type)
    names = {b[0] for b in base}
    steps = [(s, t, a, [x for x in changed[s] if x in names and x != s] if s in changed else list(deps), d)
             for s, t, a, deps, d in base]
    if not changed:
        return [(s, t, a, list(deps), d) for s, t, a, deps, d in base]  # the code's own plan, unchanged
    ordered, done = [], set()
    while len(ordered) < len(steps):
        ready = [s for s in steps if s[0] not in done and set(s[3]) <= done]
        if not ready:  # a cycle slipped in (should be impossible): fall back to the defaults
            return [(s, t, a, list(deps), d) for s, t, a, deps, d in base]
        for s in ready:
            ordered.append(s)
            done.add(s[0])
    return ordered


def stages(plan: list[tuple]) -> list[list[str]]:
    """Steps grouped by how early they can start: everything in one group runs at the same time."""
    level: dict[str, int] = {}
    for step, _, _, deps, _ in plan:
        level[step] = 1 + max((level[d] for d in deps), default=-1)
    out: list[list[str]] = [[] for _ in range(max(level.values(), default=-1) + 1)]
    for step, value in level.items():
        out[value].append(step)
    return out


def set_dependencies(conn: sqlite3.Connection, workflow_type: str, deps: dict[str, list[str]], *, actor: str,
                     now: datetime | None = None) -> list[list[str]]:
    if workflow_type not in EDITABLE:
        raise WorkflowConfigError("den arbejdsgang kan ikke ændres")
    base = {s: d for s, _, _, d, _ in _plans()[workflow_type]}
    required = REQUIRED.get(workflow_type, {})
    clean: dict[str, list[str]] = {}
    for step in base:
        wanted = {d for d in deps.get(step, []) if d in base and d != step}
        missing = required.get(step, set()) - wanted
        if missing:
            raise WorkflowConfigError(f"‘{step}’ skal vente på {', '.join(sorted(missing))} (den bruger resultatet)")
        clean[step] = sorted(wanted)
    level: dict[str, int] = {}

    def depth(step: str, seen: tuple = ()) -> int:
        if step in seen:
            raise WorkflowConfigError("trinene venter på hinanden i ring; ret rækkefølgen")
        if step not in level:
            level[step] = 1 + max((depth(d, seen + (step,)) for d in clean[step]), default=-1)
        return level[step]
    for step in clean:
        depth(step)
    now = now or utc_now()
    with transaction(conn):
        conn.execute("DELETE FROM workflow_step_overrides WHERE workflow_type = ?", (workflow_type,))
        for step, value in clean.items():
            if sorted(value) != sorted(base[step]):
                conn.execute("INSERT INTO workflow_step_overrides(workflow_type, step, depends_on_json, updated_by, "
                             "updated_at) VALUES (?, ?, ?, ?, ?)", (workflow_type, step, json.dumps(value), actor,
                                                                   iso(now)))
        audit.record(conn, actor, "workflow.dependencies", "workflow", workflow_type, {"depends_on": clean}, now)
    return stages(plan_for(conn, workflow_type))


def set_lanes(conn: sqlite3.Connection, workflow_type: str, lanes: list[list[str]], *, actor: str,
              now: datetime | None = None) -> list[list[str]]:
    """Swimlane editing: the steps are placed in columns from left to right. Every step waits for the column before
    it, so steps in the same column start together."""
    base = [s for s, *_ in _plans()[workflow_type]] if workflow_type in EDITABLE else []
    if not base:
        raise WorkflowConfigError("den arbejdsgang kan ikke ændres")
    lanes = [[s for s in lane if s in base] for lane in lanes]
    lanes = [lane for lane in lanes if lane]
    placed = [s for lane in lanes for s in lane]
    if sorted(placed) != sorted(base):
        raise WorkflowConfigError("alle trin skal stå i en kolonne præcis én gang")
    column = {s: i for i, lane in enumerate(lanes) for s in lane}
    required = REQUIRED.get(workflow_type, {})
    for step, needs in required.items():
        for need in needs:
            if column[need] >= column[step]:
                raise WorkflowConfigError(f"‘{_label(step)}’ skal stå til højre for ‘{_label(need)}’ "
                                          "(den bruger resultatet)")
    deps = {s: sorted(set(lanes[column[s] - 1] if column[s] else []) | required.get(s, set())) for s in base}
    return set_dependencies(conn, workflow_type, deps, actor=actor, now=now)


def _label(step: str) -> str:
    return {"research": "Research", "draft": "Udkast", "images": "Billeder", "seo": "SEO", "geo": "GEO",
            "review": "Chefredaktør", "verify": "Verificering", "enrich": "Berigelse", "assess": "Vurdering",
            "scan": "Trends", "select": "Valg af historier"}.get(step, step)


def reset(conn: sqlite3.Connection, workflow_type: str, *, actor: str) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM workflow_step_overrides WHERE workflow_type = ?", (workflow_type,))
        audit.record(conn, actor, "workflow.reset", "workflow", workflow_type, {})


# -- periodic agents ---------------------------------------------------------------------------------------------

def periodic(conn: sqlite3.Connection, defaults: tuple) -> list[tuple[str, str, str, int, bool]]:
    """(workflow, subject type, subject, every N hours, enabled) with the owner's changes."""
    try:
        changed = {r[0]: (r[1], bool(r[2])) for r in conn.execute(
            "SELECT workflow_type, every_hours, enabled FROM periodic_overrides")}
    except sqlite3.OperationalError:
        changed = {}
    return [(w, st, sub, *changed.get(w, (hours, True))) for w, st, sub, hours in defaults]


def set_periodic(conn: sqlite3.Connection, workflow_type: str, every_hours: int, enabled: bool, *, actor: str,
                 now: datetime | None = None) -> None:
    from .agents.orchestrator import AUTOPILOT, PERIODIC
    if workflow_type not in {w for w, _, _, _ in PERIODIC + AUTOPILOT}:
        raise WorkflowConfigError("ukendt fast kørsel")
    if not 1 <= int(every_hours) <= 168:
        raise WorkflowConfigError("vælg 1-168 timer")
    now = now or utc_now()
    with transaction(conn):
        conn.execute("INSERT INTO periodic_overrides(workflow_type, every_hours, enabled, updated_by, updated_at) "
                     "VALUES (?, ?, ?, ?, ?) ON CONFLICT(workflow_type) DO UPDATE SET every_hours = "
                     "excluded.every_hours, enabled = excluded.enabled, updated_by = excluded.updated_by, "
                     "updated_at = excluded.updated_at", (workflow_type, int(every_hours), int(enabled), actor,
                                                          iso(now)))
        audit.record(conn, actor, "workflow.periodic", "workflow", workflow_type,
                     {"every_hours": int(every_hours), "enabled": enabled}, now)


# -- flow layout -------------------------------------------------------------------------------------------------

def layout(conn: sqlite3.Connection) -> dict[str, tuple[float, float]]:
    try:
        return {r[0]: (r[1], r[2]) for r in conn.execute("SELECT node_id, x, y FROM flow_layout")}
    except sqlite3.OperationalError:
        return {}


def save_layout(conn: sqlite3.Connection, positions: dict[str, tuple[float, float]], *, known: set[str]) -> int:
    now = iso(utc_now())
    saved = 0
    with transaction(conn):
        for node, (x, y) in positions.items():
            if node in known and -2000 <= x <= 5000 and -2000 <= y <= 5000:
                conn.execute("INSERT INTO flow_layout(node_id, x, y, updated_at) VALUES (?, ?, ?, ?) ON CONFLICT("
                             "node_id) DO UPDATE SET x = excluded.x, y = excluded.y, updated_at = excluded.updated_at",
                             (node, float(x), float(y), now))
                saved += 1
    return saved


def reset_layout(conn: sqlite3.Connection) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM flow_layout")
