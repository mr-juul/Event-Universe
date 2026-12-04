"""Versioned site configuration: features, settings, brand and design version, set globally, per site group or per
site. Code defaults are the starting point; every override is an explicit revision with an author, a note and a
validation result. Effective configuration = defaults <- global <- groups (by priority) <- site.

Changes are made as drafts, validated against every affected site, previewed, then activated. Activation never
edits an older revision; rollback activates a copy of an older revision as a new version.

Site Management M1 adds four kinds administered centrally (``legal``, ``ads``, ``files``, ``seo``; see
``site_management``). Their drafts additionally need an explicit, recorded approval bound to the exact data before
activation, and their rollback or removal creates a draft that goes through the same approval."""
from __future__ import annotations

import copy
import hashlib
import json
import re
import sqlite3
from datetime import datetime
from typing import Any, Callable, Mapping

from . import audit, design_system as ds, site_management as sm
from .db import iso, transaction, utc_now

CORE_KINDS = ("features", "settings", "brand", "design")
KINDS = CORE_KINDS  # the kinds of the generic configuration page (unchanged)
ALL_KINDS = CORE_KINDS + sm.MANAGED_KINDS


class ConfigError(ValueError):
    pass


# key: (label, default, requirement). A requirement blocks enabling until the owner approves it.
FEATURES: dict[str, tuple[str, bool, str | None]] = {
    "event_calendar": ("Event calendar", True, None),
    "search": ("Search", True, None),
    "category_filters": ("Category filters", True, None),
    "event_details": ("Event detail pages", True, None),
    "ticket_links": ("Ticket links", True, None),
    "editorial_articles": ("Editorial articles", True, None),
    "weekend_guides": ("Weekend guides", False, None),
    "map_view": ("Map view", False, "external map tiles (third-party service)"),
    "favorites": ("Favourites", False, "visitor accounts or stored personal data"),
    "recommendations": ("Personal recommendations", False, "visitor profiling (personal data)"),
    "newsletter": ("Newsletters", False, "an e-mail service and subscriber data"),
    # Visitors' messages are stored locally and deleted on the schedule in the privacy policy; switched on in the
    # go-live guide together with the privacy policy section that describes it.
    "contact_form": ("Contact form", False, None),
}

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,120}\.[a-z]{2,}$", re.I)
# key: (label, default, type, constraint)
SETTINGS: dict[str, tuple[str, Any, str, Any]] = {
    "locale": ("Language", "da-DK", "enum", ("da-DK", "en-GB")),
    "timezone": ("Time zone", "Europe/Copenhagen", "enum", ("Europe/Copenhagen",)),
    "listing_days": ("Days ahead in listings", 60, "int", (1, 365)),
    "page_size": ("Events per page", 24, "int", (6, 60)),
    "weekend_guide_min_events": ("Minimum events for a weekend guide", 5, "int", (0, 100)),
    "tagline": ("Tagline", "", "text", 120),
    "contact_email": ("Contact e-mail", "", "email", 120),
    # "live": the owner has put this site on the internet (indexing allowed, ads may load) even while Shadow Mode
    # keeps the agents' external actions switched off.
    "public_status": ("Public status", "preview", "enum", ("preview", "live")),
    "local_hints": ("Local hints for agents", "", "text", 1000),
    # Production quotas (Phase 8.4); 0 = no limit. quota_site_* apply per site, the others to the whole platform
    # and are read from the global scope only.
    "quota_articles_per_week": ("Quota: new articles per 7 days (all sites)", 0, "int", (0, 100000)),
    "quota_research_tasks_per_day": ("Quota: research tasks per 24 h", 0, "int", (0, 100000)),
    "quota_image_requests_per_day": ("Quota: image research requests per 24 h", 0, "int", (0, 100000)),
    "quota_pipeline_runs_per_day": ("Quota: pipeline runs (workflows) per 24 h", 0, "int", (0, 100000)),
    "quota_retries_per_day": ("Quota: task retries per 24 h", 0, "int", (0, 100000)),
    "quota_site_tasks_per_day": ("Quota: agent tasks per site per 24 h", 0, "int", (0, 100000)),
    "quota_site_articles_per_week": ("Quota: new articles per site per 7 days", 0, "int", (0, 100000)),
    "quota_site_image_requests_per_day": ("Quota: new image research requests per site per 24 h", 0, "int",
                                          (0, 100000)),
}


def defaults(kind: str) -> dict:
    if kind == "features":
        return {k: v[1] for k, v in FEATURES.items()}
    if kind == "settings":
        return {k: v[1] for k, v in SETTINGS.items()}
    if kind == "brand":
        return copy.deepcopy(ds.BASE_BRAND)
    if kind == "design":
        return {"version": ds.DEFAULT_DESIGN_VERSION}
    if kind in sm.MANAGED_KINDS:
        return sm.defaults(kind)
    raise ConfigError(f"unknown configuration kind {kind!r}")


def _problem(message: str, level: str = "error") -> dict:
    return {"level": level, "message": message}


def validate_data(kind: str, data: Any) -> list[dict]:
    """Checks one revision on its own. Overrides may be partial (except design)."""
    if not isinstance(data, Mapping):
        return [_problem("configuration must be a set of named values")]
    if kind == "features":
        out = []
        for key, value in data.items():
            if key not in FEATURES:
                out.append(_problem(f"unknown feature {key!r}"))
            elif not isinstance(value, bool):
                out.append(_problem(f"feature {key} must be on or off"))
            elif value and FEATURES[key][2]:
                out.append(_problem(f"{FEATURES[key][0]} needs owner approval first: {FEATURES[key][2]}"))
        return out
    if kind == "settings":
        out = []
        for key, value in data.items():
            if key not in SETTINGS:
                out.append(_problem(f"unknown setting {key!r}"))
                continue
            label, _, kind_, rule = SETTINGS[key]
            if kind_ == "enum" and value not in rule:
                out.append(_problem(f"{label} must be one of {', '.join(rule)}"))
            elif kind_ == "int" and (isinstance(value, bool) or not isinstance(value, int)
                                    or not rule[0] <= value <= rule[1]):
                out.append(_problem(f"{label} must be a whole number from {rule[0]} to {rule[1]}"))
            elif kind_ in ("text", "email") and (not isinstance(value, str) or len(value) > rule):
                out.append(_problem(f"{label} must be text of at most {rule} characters"))
            elif kind_ == "email" and value and not _EMAIL.match(value):
                out.append(_problem(f"{label} is not an e-mail address"))
        return out
    if kind == "brand":
        return ds.validate_brand(data, partial=True)
    if kind == "design":
        return ds.validate_design(data) if data else []
    if kind in sm.MANAGED_KINDS:
        return sm.validate(kind, data)
    return [_problem(f"unknown configuration kind {kind!r}")]


def _merge(base: dict, override: Mapping) -> dict:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _sources(override: Mapping, scope: str, sources: dict, prefix: str = "") -> None:
    for key, value in override.items():
        if isinstance(value, Mapping):
            _sources(value, scope, sources, f"{prefix}{key}.")
        else:
            sources[f"{prefix}{key}"] = scope


class ConfigStore:
    def __init__(self, conn: sqlite3.Connection, clock: Callable[[], datetime] = utc_now):
        self.conn, self.clock = conn, clock

    # -- reading ---------------------------------------------------------------------------------------------------
    def scope_exists(self, scope: str) -> bool:
        if scope == "global":
            return True
        prefix, _, ident = scope.partition(":")
        table = {"group": ("site_groups", "group_id"), "site": ("sites", "site_id")}.get(prefix)
        return bool(table and ident and self.conn.execute(
            f"SELECT 1 FROM {table[0]} WHERE {table[1]} = ?", (ident,)).fetchone())

    def scopes_for_site(self, site_id: str) -> list[str]:
        groups = [r[0] for r in self.conn.execute(
            "SELECT g.group_id FROM site_group_members m JOIN site_groups g ON g.group_id = m.group_id "
            "WHERE m.site_id = ? ORDER BY g.priority, g.group_id", (site_id,))]
        return ["global", *(f"group:{g}" for g in groups), f"site:{site_id}"]

    def sites_for_scope(self, scope: str) -> list[str]:
        if scope == "global":
            return [r[0] for r in self.conn.execute("SELECT site_id FROM sites ORDER BY domain")]
        prefix, _, ident = scope.partition(":")
        if prefix == "group":
            return [r[0] for r in self.conn.execute(
                "SELECT m.site_id FROM site_group_members m JOIN sites s ON s.site_id = m.site_id WHERE m.group_id = ? "
                "ORDER BY s.domain", (ident,))]
        return [ident]

    def active(self, scope: str, kind: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM config_revisions WHERE scope = ? AND kind = ? AND status = 'active'",
                                 (scope, kind)).fetchone()

    def revision(self, revision_id: int) -> sqlite3.Row:
        row = self.conn.execute("SELECT * FROM config_revisions WHERE revision_id = ?", (revision_id,)).fetchone()
        if row is None:
            raise ConfigError(f"unknown revision {revision_id}")
        return row

    def history(self, *, scope: str | None = None, kind: str | None = None, limit: int = 200) -> list[dict]:
        where, params = [], []
        if scope:
            where.append("scope = ?")
            params.append(scope)
        if kind:
            where.append("kind = ?")
            params.append(kind)
        sql = ("SELECT * FROM config_revisions" + (" WHERE " + " AND ".join(where) if where else "")
               + " ORDER BY revision_id DESC LIMIT ?")
        return [dict(r) for r in self.conn.execute(sql, (*params, limit))]

    def effective(self, site_id: str, kind: str, *, replace: Mapping[tuple[str, str], Mapping] | None = None) -> dict:
        """{'data': merged values, 'sources': {key: scope}}. ``replace`` substitutes a scope's data (for previews)."""
        data, sources = defaults(kind), {}
        for scope in self.scopes_for_site(site_id):
            if replace and (scope, kind) in replace:
                override = replace[(scope, kind)]
            else:
                row = self.active(scope, kind)
                override = json.loads(row["data_json"]) if row else None
            if override:
                data = _merge(data, override)
                _sources(override, scope, sources)
        return {"data": data, "sources": sources}

    def effective_all(self, site_id: str) -> dict[str, dict]:
        return {kind: self.effective(site_id, kind) for kind in KINDS}

    def effective_managed(self, site_id: str) -> dict[str, dict]:
        """The Site Management kinds (legal, ads, files, seo) for one site."""
        return {kind: self.effective(site_id, kind) for kind in sm.MANAGED_KINDS}

    def _site(self, site_id: str):
        from .sites import Site
        return Site.from_row(self.conn.execute("SELECT * FROM sites WHERE site_id = ?", (site_id,)).fetchone())

    def site_checks(self, site_id: str, kind: str, replace: Mapping[tuple[str, str], Mapping] | None = None
                    ) -> list[dict]:
        """The merged configuration of one site for one kind (errors and warnings), with an optional previewed
        replacement of a scope's data."""
        merged = self.effective(site_id, kind, replace=replace)["data"]
        if kind == "brand":
            return ds.validate_brand(merged)
        if kind == "design":
            return ds.validate_design(merged)
        if kind not in sm.MANAGED_KINDS:
            out = validate_data(kind, merged)
        else:
            out = []
        site = self._site(site_id)

        def other(k: str) -> dict:
            return self.effective(site_id, k, replace=replace)["data"]
        if kind in sm.MANAGED_KINDS:
            out += sm.site_problems(kind, merged, site=site, effective=other, today=self.clock().date())
        if kind in ("settings", "ads"):
            out += [{**p, "cross": True} for p in sm.legal_warnings(site=site, effective=other)]
        return out

    # -- validation and preview ------------------------------------------------------------------------------------
    def validate(self, scope: str, kind: str, data: Mapping) -> list[dict]:
        """The revision itself, then the merged result for every site the scope affects."""
        if kind not in ALL_KINDS:
            return [_problem(f"unknown configuration kind {kind!r}")]
        if not self.scope_exists(scope):
            return [_problem(f"unknown scope {scope!r}")]
        problems = (sm.validate(kind, data, today=self.clock().date()) if kind in sm.MANAGED_KINDS
                    else validate_data(kind, data))
        if any(p["level"] == "error" for p in problems):
            return problems
        if kind == "legal":
            history = [json.loads(r[0]) for r in self.conn.execute(
                "SELECT data_json FROM config_revisions WHERE scope = ? AND kind = 'legal' AND status IN "
                "('active', 'superseded') ORDER BY revision_id DESC", (scope,))]
            problems += sm.legal.version_problems(history, data)
        for site_id in self.sites_for_scope(scope):
            domain = self.conn.execute("SELECT domain FROM sites WHERE site_id = ?", (site_id,)).fetchone()[0]
            for p in self.site_checks(site_id, kind, replace={(scope, kind): data}):
                # core kinds report merged errors only (unchanged); Site Management kinds also their warnings, and
                # any kind the warning that it would leave a legal page incomplete
                if p["level"] == "error" or kind in sm.MANAGED_KINDS or p.get("cross"):
                    problems.append(_problem(f"{domain}: {p['message']}", p["level"]))
        return problems

    def impact(self, scope: str, kind: str, data: Mapping) -> list[dict]:
        """Per affected site: effective values now and with this data, and which keys change."""
        out = []
        for site_id in self.sites_for_scope(scope):
            before = self.effective(site_id, kind)["data"]
            after = self.effective(site_id, kind, replace={(scope, kind): data})["data"]
            flat_before, flat_after = _flatten(before), _flatten(after)
            changed = sorted(k for k in set(flat_before) | set(flat_after) if flat_before.get(k) != flat_after.get(k))
            domain = self.conn.execute("SELECT domain FROM sites WHERE site_id = ?", (site_id,)).fetchone()[0]
            out.append({"site_id": site_id, "domain": domain, "changed": changed,
                        "before": {k: flat_before.get(k) for k in changed},
                        "after": {k: flat_after.get(k) for k in changed}})
        return out

    # -- writing ---------------------------------------------------------------------------------------------------
    def draft(self, scope: str, kind: str, data: Mapping, *, actor: str, note: str = "") -> int:
        if kind not in ALL_KINDS:
            raise ConfigError(f"unknown configuration kind {kind!r}")
        if not self.scope_exists(scope):
            raise ConfigError(f"unknown scope {scope!r}")
        secrets = sm.secrets_in(kind, data)
        if secrets:  # checked before anything is written: history is immutable
            raise ConfigError("not saved: " + secrets[0]["message"])
        problems = self.validate(scope, kind, data)
        now = self.clock()
        with transaction(self.conn):
            current = self.active(scope, kind)
            version = (self.conn.execute("SELECT COALESCE(MAX(version), 0) FROM config_revisions WHERE scope = ? AND "
                                         "kind = ?", (scope, kind)).fetchone()[0]) + 1
            cursor = self.conn.execute(
                "INSERT INTO config_revisions(scope, kind, version, data_json, status, note, based_on, validation_json, "
                "created_by, created_at) VALUES (?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?)",
                (scope, kind, version, json.dumps(data, sort_keys=True), note.strip()[:500],
                 current["revision_id"] if current else None, json.dumps(problems), actor, iso(now)))
            audit.record(self.conn, actor, "config.draft", "config_revision", str(cursor.lastrowid),
                         {"scope": scope, "kind": kind, "version": version}, now)
        return cursor.lastrowid

    def activate(self, revision_id: int, *, actor: str) -> dict:
        now = self.clock()
        with transaction(self.conn):
            row = self.revision(revision_id)
            if row["status"] != "draft":
                raise ConfigError(f"revision {revision_id} is {row['status']}, not a draft")
            current = self.active(row["scope"], row["kind"])
            if (current["revision_id"] if current else None) != row["based_on"]:
                raise ConfigError("another revision was activated after this draft was made; create a new draft")
            if row["kind"] in sm.APPROVAL_KINDS and not self.approved(row):
                raise ConfigError(f"{sm.KIND_LABELS[row['kind']]} changes need an explicit approval before activation")
            data = json.loads(row["data_json"])
            problems = self.validate(row["scope"], row["kind"], data)  # again: other scopes may have changed
            if any(p["level"] == "error" for p in problems):
                self.conn.execute("UPDATE config_revisions SET validation_json = ? WHERE revision_id = ?",
                                  (json.dumps(problems), revision_id))
                raise ConfigError("validation failed: " + "; ".join(p["message"] for p in problems
                                                                    if p["level"] == "error"))
            impact = self.impact(row["scope"], row["kind"], data)
            if current:
                self.conn.execute("UPDATE config_revisions SET status = 'superseded' WHERE revision_id = ?",
                                  (current["revision_id"],))
            self.conn.execute("UPDATE config_revisions SET status = 'active', activated_by = ?, activated_at = ?, "
                              "validation_json = ? WHERE revision_id = ?",
                              (actor, iso(now), json.dumps(problems), revision_id))
            audit.record(self.conn, actor, "config.activate", "config_revision", str(revision_id),
                         {"scope": row["scope"], "kind": row["kind"], "version": row["version"],
                          "sites_changed": [i["domain"] for i in impact if i["changed"]]}, now)
        return {"revision_id": revision_id, "impact": impact}

    def discard(self, revision_id: int, *, actor: str) -> None:
        with transaction(self.conn):
            row = self.revision(revision_id)
            if row["status"] != "draft":
                raise ConfigError("only drafts can be discarded")
            self.conn.execute("UPDATE config_revisions SET status = 'discarded' WHERE revision_id = ?", (revision_id,))
            audit.record(self.conn, actor, "config.discard", "config_revision", str(revision_id), {}, self.clock())

    def rollback(self, revision_id: int, *, actor: str, note: str = "") -> dict:
        """Activate a copy of an earlier revision of the same scope and kind (history is kept). For kinds that need
        approval the copy is only drafted: it is approved and activated like any other change."""
        old = self.revision(revision_id)
        if old["status"] not in ("superseded", "active"):
            raise ConfigError("only revisions that were active can be restored")
        draft = self.draft(old["scope"], old["kind"], json.loads(old["data_json"]), actor=actor,
                           note=note or f"rollback to v{old['version']} (revision {revision_id})")
        if old["kind"] in sm.APPROVAL_KINDS:
            return {"revision_id": draft, "activated": False, "impact": []}
        return self.activate(draft, actor=actor)

    def clear(self, scope: str, kind: str, *, actor: str, note: str = "") -> dict:
        """Remove a scope's override by activating an empty revision (the scope inherits again); drafted only for
        kinds that need approval."""
        draft = self.draft(scope, kind, {}, actor=actor, note=note or "override removed")
        if kind in sm.APPROVAL_KINDS:
            return {"revision_id": draft, "activated": False, "impact": []}
        return self.activate(draft, actor=actor)

    # -- approval (Site Management kinds) ----------------------------------------------------------------------------
    @staticmethod
    def data_digest(row: sqlite3.Row) -> str:
        return hashlib.sha256(row["data_json"].encode("utf-8")).hexdigest()

    def approval(self, revision_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM config_approvals WHERE revision_id = ?", (revision_id,)).fetchone()

    def approved(self, row: sqlite3.Row) -> bool:
        found = self.approval(row["revision_id"])
        return bool(found and found["data_sha256"] == self.data_digest(row))

    def approve(self, revision_id: int, *, actor: str, statement: str = sm.APPROVAL_STATEMENT) -> None:
        """Record that a person reviewed the final content of a valid draft. Never activates anything."""
        now = self.clock()
        statement = " ".join((statement or "").split())[:500]
        if not statement:
            raise ConfigError("an approval statement is required")
        with transaction(self.conn):
            row = self.revision(revision_id)
            if row["kind"] not in sm.APPROVAL_KINDS:
                raise ConfigError(f"{row['kind']} revisions are activated without a separate approval")
            if row["status"] != "draft":
                raise ConfigError(f"revision {revision_id} is {row['status']}; only drafts can be approved")
            if self.approval(revision_id):
                raise ConfigError(f"revision {revision_id} is already approved")
            problems = self.validate(row["scope"], row["kind"], json.loads(row["data_json"]))
            errors = [p["message"] for p in problems if p["level"] == "error"]
            if errors:
                raise ConfigError("cannot approve a draft with validation errors: " + "; ".join(errors[:3]))
            self.conn.execute("INSERT INTO config_approvals(revision_id, data_sha256, statement, approved_by, "
                              "approved_at) VALUES (?, ?, ?, ?, ?)",
                              (revision_id, self.data_digest(row), statement, actor, iso(now)))
            audit.record(self.conn, actor, "config.approve", "config_revision", str(revision_id),
                         {"scope": row["scope"], "kind": row["kind"], "version": row["version"]}, now)

    def pending(self, *, site_id: str | None = None, kinds: tuple[str, ...] = ALL_KINDS) -> list[dict]:
        """Drafts not yet activated or discarded (for one site: drafts in any scope that affects it), with their
        approval state."""
        rows = [dict(r) for r in self.conn.execute(
            "SELECT * FROM config_revisions WHERE status = 'draft' ORDER BY revision_id DESC")]
        scopes = set(self.scopes_for_site(site_id)) if site_id else None
        out = []
        for r in rows:
            if r["kind"] not in kinds or (scopes is not None and r["scope"] not in scopes):
                continue
            approval = self.approval(r["revision_id"])
            r["approved"] = bool(approval and approval["data_sha256"] == hashlib.sha256(
                r["data_json"].encode("utf-8")).hexdigest())
            r["needs_approval"] = r["kind"] in sm.APPROVAL_KINDS
            out.append(r)
        return out


def _flatten(data: Mapping, prefix: str = "") -> dict:
    out = {}
    for key, value in data.items():
        if isinstance(value, Mapping):
            out.update(_flatten(value, f"{prefix}{key}."))
        else:
            out[f"{prefix}{key}"] = value
    return out


# -- site groups -----------------------------------------------------------------------------------------------------

_GROUP_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def create_group(conn: sqlite3.Connection, group_id: str, name: str, *, actor: str, priority: int = 100,
                 description: str = "", clock: Callable[[], datetime] = utc_now) -> None:
    if not _GROUP_ID.match(group_id or ""):
        raise ConfigError("group id: lowercase letters, digits and dashes, at most 40")
    if not name.strip() or len(name) > 80:
        raise ConfigError("group name: 1-80 characters")
    if not 0 <= priority <= 1000:
        raise ConfigError("group priority: 0-1000 (lower applies first)")
    with transaction(conn):
        if conn.execute("SELECT 1 FROM site_groups WHERE group_id = ?", (group_id,)).fetchone():
            raise ConfigError(f"group {group_id} exists")
        conn.execute("INSERT INTO site_groups(group_id, name, description, priority, created_by, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?)", (group_id, name.strip(), description.strip()[:300], priority, actor,
                                                   iso(clock())))
        audit.record(conn, actor, "site_group.create", "site_group", group_id, {"name": name}, clock())


def set_membership(conn: sqlite3.Connection, group_id: str, site_id: str, member: bool, *, actor: str,
                   clock: Callable[[], datetime] = utc_now) -> None:
    if not conn.execute("SELECT 1 FROM site_groups WHERE group_id = ?", (group_id,)).fetchone():
        raise ConfigError(f"unknown group {group_id}")
    if not conn.execute("SELECT 1 FROM sites WHERE site_id = ?", (site_id,)).fetchone():
        raise ConfigError(f"unknown site {site_id}")
    with transaction(conn):
        if member:
            conn.execute("INSERT OR IGNORE INTO site_group_members(group_id, site_id, added_by, added_at) "
                         "VALUES (?, ?, ?, ?)", (group_id, site_id, actor, iso(clock())))
        else:
            conn.execute("DELETE FROM site_group_members WHERE group_id = ? AND site_id = ?", (group_id, site_id))
        store = ConfigStore(conn, clock)
        for kind in ALL_KINDS:
            errors = [p["message"] for p in store.site_checks(site_id, kind) if p["level"] == "error"]
            if errors:
                raise ConfigError(f"membership change refused, the site's {kind} would be invalid: {errors[0]}")
        audit.record(conn, actor, "site_group.add" if member else "site_group.remove", "site_group", group_id,
                     {"site_id": site_id}, clock())


def groups(conn: sqlite3.Connection) -> list[dict]:
    return [{**dict(r), "sites": [x[0] for x in conn.execute(
        "SELECT s.domain FROM site_group_members m JOIN sites s ON s.site_id = m.site_id WHERE m.group_id = ? "
        "ORDER BY s.domain", (r["group_id"],))]}
        for r in conn.execute("SELECT * FROM site_groups ORDER BY priority, group_id")]
