# Event Universe — AI budget

Hard, persistent spending control for real AI providers (`ai_budget.py`, migration 0009, ADR-0054/0055).

## Ceilings (`ai_budget_limits`)

| Key | USD | Meaning |
|---|---:|---|
| `phase7_total_usd` | 2.00 | Cumulative for all of Phase 7, all purposes |
| `phase71_test_usd` | 0.10 | Phase 7.1 connectivity tests (counted inside the Phase 7 total) |
| `per_request_usd` | 0.05 | Worst-case cost of a single request |

Concurrency is 1: a request is refused while another is reserved or in flight.

Ceilings can be **lowered** (`web providers budget --lower KEY USD`, audited) but never raised or removed: database
triggers reject any increase and any deletion, so no command — and no bug — can raise or reset the budget. Raising
a ceiling requires the owner's written approval and a reviewed migration.

## Lifecycle of a request (`ai_requests`)

1. **Reserve** (`BEGIN IMMEDIATE`): refuse if pricing is unknown, any request has an unknown cost, another request
   is in flight, the idempotency key was used before, or the worst-case cost breaks a ceiling. Worst case = input
   cap × highest input rate (incl. cache writes) + output cap × output rate, with the long-context multipliers when
   the cap exceeds the threshold, rounded up to the micro-dollar.
2. **Sent**: committed before the network call.
3. **Finish**: actual cost from reported usage — uncached input × input rate + cached × cached rate + cache writes
   × cache-write rate + output (reasoning included) × output rate.

Stale records are swept at the next reservation: reserved but never sent after 10 minutes → `released` (zero);
sent without an outcome after timeout + 60 s → `outcome_unknown` (unknown).

Committed amount = actual costs + reservations of in-flight requests + reservations of unknown-cost requests.
Remaining = ceiling − committed.

## Unknown outcomes and reconciliation

An unknown cost blocks **all** further requests. The owner checks the OpenAI usage dashboard (Usage → filter by
project and the time of the request; the application request id was sent as `X-Client-Request-Id`, the provider id
is in `web providers usage` when known) and records the figure:

```
python -m event_universe web providers reconcile <request_id> --cost 0.0004 --note "usage dashboard 2026-11-13"
```

Reconciliation never resends the request.

## The OpenAI project spend limit (owner check)

The application never changes billing. Before the smoke test, confirm in the OpenAI platform:

1. Settings → Billing: prepaid credits only, **auto-recharge off**.
2. Settings → (the Event Universe project) → **Limits**: set a monthly project spend limit (e.g. USD 2–5). When it is
   reached the API answers 429 `project_spend_limit_exceeded`, recorded as `quota_exhausted` at zero cost.
3. Settings → Usage: costs per project and day, used for reconciliation.

The project limit is a second, independent ceiling; the application ceilings above are authoritative for Phase 7.
