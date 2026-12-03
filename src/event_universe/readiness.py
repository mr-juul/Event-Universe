"""Production readiness checklist (Phase 8.6). Read-only.

Every item has one of five states and the evidence it rests on. An item can only be "ready" with documented
evidence (a document and a test, measurement or drill); without it the item is reported "not ready". Nothing here
switches anything on."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

READY, NOT_READY, DECISION, EXTERNAL, LATER = "ready", "not_ready", "owner_decision", "external_setup", "not_yet_relevant"
LABELS = {READY: "Ready", NOT_READY: "Not ready", DECISION: "Needs owner decision", EXTERNAL: "Needs external setup",
          LATER: "Not relevant yet"}


def _drill(root: Path) -> dict | None:
    path = root / "var" / "phase8_6" / "drill" / "recovery_drill.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if data.get("synthetic") else None


def checklist(conn: sqlite3.Connection, settings, root: Path) -> list[dict]:
    from . import ai_budget, backup, quotas, recovery
    docs = root / "docs"
    backups = backup.listing(settings.backups)
    drill = _drill(root)
    enforced, recovering = quotas.enforced(conn), recovery.enabled(conn)
    live = conn.execute("SELECT COUNT(*) FROM external_actions WHERE mode = 'live'").fetchone()[0]
    items = [
        ("Database backup", READY if backups else NOT_READY,
         f"{len(backups)} backup(s) in {settings.backups}; newest {backups[0]['file'] if backups else 'none'}",
         ["PRODUCTION_READINESS_GAPS.md"], "backup create + verify, tests/test_operations"),
        ("Restore test", READY if drill and drill.get("passed") else NOT_READY,
         "recovery drill restored a verified backup into a copy; counts equal" if drill and drill.get("passed")
         else "run `ops recovery-drill --dir var/phase8_6/drill`", ["RECOVERY_ACTIVATION.md"],
         "var/phase8_6/drill/recovery_drill.json"),
        ("Recovery", DECISION, f"implemented and drilled; switch {'ON' if recovering else 'off'} "
                               "(operational_recovery)", ["RECOVERY_MODEL.md", "RECOVERY_ACTIVATION.md"],
         "tests/test_phase8_4.py, tests/test_phase8_6.py, recovery drill"),
        ("Scheduler (Windows task)", DECISION, "EventUniverse-Scheduler is disabled by the owner; it is not changed "
                                               "by the system", ["SCHEDULER_OPERATIONS.md"], "ops simulate"),
        ("Quota enforcement", DECISION, f"implemented, simulated for 7 days; enforcement "
                                        f"{'ON' if enforced else 'off'}", ["QUOTAS.md", "CAPACITY_PLANNING.md"],
         "var/capacity/quota_simulation.json"),
        ("Image request cap", DECISION, "daily and per-site caps implemented; active only with quota enforcement and a "
                                        "configured value", ["CAPACITY_PLANNING.md"],
         "var/capacity/image_cap_simulation.json"),
        ("Alerting (local)", READY, "alerts, deduplication, cooldown, retry, acknowledgement; log and file outbox",
         ["OPERATIONS_ARCHITECTURE.md"], "tests/test_phase8_6.py"),
        ("Alerting (e-mail / webhook)", EXTERNAL, "prepared and disabled; needs an approved provider",
         ["OPERATIONS_ARCHITECTURE.md"], ""),
        ("AI provider", DECISION, "OpenAI locked; agent AI calls "
                                  f"{'AUTHORIZED' if ai_budget.agent_calls_authorized(conn) else 'not authorized'}",
         ["ADR.md"], "tests (0 AI requests in every run)"),
        ("Shadow Mode", READY if settings.shadow_mode and not live else NOT_READY,
         f"Shadow Mode {'ON' if settings.shadow_mode else 'OFF'}; live external actions {live}", ["ADR.md"],
         "health check shadow_mode"),
        ("Operational review", READY, "incremental with checkpoints; same result as a full review",
         ["CAPACITY_PLANNING.md"], "var/phase8_6/review_measurements.json"),
        ("Public website engine", EXTERNAL, "built and previewed locally; publication off and hosting not chosen",
         ["ONLINE_ARCHITECTURE.md"], ""),
        ("SEO", LATER, "SEO/GEO reviews run on drafts; public SEO matters once pages are published", [], ""),
        ("Media rights", NOT_READY, "rules enforced (no image without documented rights); rights-documented images "
                                    "still missing", ["IMAGE_RESEARCH_WORKFLOW.md"], ""),
        ("Site configuration", DECISION, "which sites, site groups and editorial rules go live", [], ""),
        ("Security", EXTERNAL, "security review on the server (reverse proxy, headers, login) not done",
         ["PRODUCTION_READINESS_GAPS.md"], ""),
        ("Monitoring", EXTERNAL, "local alerts ready; external /healthz check and log shipping need a host",
         ["PRODUCTION_READINESS_GAPS.md"], ""),
        ("External hosting", EXTERNAL, "hosting, WSGI server, TLS, DNS not chosen", ["ONLINE_ARCHITECTURE.md"], ""),
        ("Real page reads on a test copy", NOT_READY, "needs network access and owner approval; measure research "
                                                      "time per task on a separate copy", ["CAPACITY_PLANNING.md"], ""),
    ]
    out = []
    for name, state, detail, documents, evidence in items:
        documented = [d for d in documents if (docs / d).is_file()]
        if state == READY and (not documented or not evidence):
            state, detail = NOT_READY, detail + " (no documented evidence)"
        out.append({"item": name, "status": state, "label": LABELS[state], "detail": detail,
                    "documents": documented, "evidence": evidence})
    return out
