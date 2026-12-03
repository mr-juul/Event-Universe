# Editorial Studio guide (Phase 8.3)

Control Center → **EDITORIAL STUDIO → Production line** (`/studio`). Viewers see everything; editors run
deterministic steps and make the decisions listed below. Nothing here publishes.

| Tab | Shows | Editor actions |
|---|---|---|
| Production line | New events, events under research, dossiers (and those needing attention), trends, ideas, articles in production, approved automatically, on hold, revisions, image candidates, rights review, eligible site pairs; every article with its current stage, responsible agent and next step; schedules with next run | – |
| Article (click a row) | Status, current stage, next step; all 10 stages with status, responsible agent, tasks, attempts, errors, waits, dependencies, hold reasons; revisions with reasons, source changes, decisions, comments; local variants | comment; local variant |
| Dossiers | Current dossiers of upcoming events with fact-status counts and confidence | refresh all / one |
| Discovery | New events, material changes, cancellations, duplicate candidates, sources with trust rank and last run | – |
| Trends | Findings with scope, period, number of events, priority, angle and evidence | scan; plan briefs |
| Planning | Briefs with format, status, value, priority, suggested sites and similarity verdict; brief detail with all fields | commission; reject (reason) |
| Image research | Requests and candidates with source checks | register candidate; send to rights review; approve (documented) / reject (reason) |
| Distribution | Matrix article × site (eligible / blocked with reason; variant marker) | recalculate |
| Exceptions | Only concrete, documented human exceptions: editorial holds, open site exceptions, image rights reviews, source conflicts on events in articles – with reason, documentation, affected sites, owner, since, possible actions | act on the linked page |
| AI readiness | AI authorization (locked), AI request count, role routing; per agent what is deterministic now and what may use AI later | – |

An ordinary article that passes every check is approved automatically and never appears under Exceptions. Approving
a held article still requires all mandatory checks to have passed (Article drafts page).

CLI equivalents: `python -m event_universe pipeline dashboard | dossier EVENT | dossiers | trends | plan |
commission BRIEF | images | distribution | trace CONTENT | exceptions | schedules | demo-db`.
