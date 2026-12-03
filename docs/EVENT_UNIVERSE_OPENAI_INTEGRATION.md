# Event Universe — OpenAI API integration

Status (Phase 7.1): **implemented and tested with mocked HTTP; not connected** — `OPENAI_API_KEY` is not set on
this machine, so the one permitted smoke test has not been run. No agent may use the provider.

## Endpoint and request

`POST https://api.openai.com/v1/responses`, HTTPS only, Python standard library (`http.client`, `ssl` default
context). Headers: `Authorization: Bearer <key>`, `Content-Type: application/json`, `X-Client-Request-Id: <app
request id>` (lets OpenAI support look up a request whose response was lost), optional `OpenAI-Project` from the
profile's non-secret `project_id`. Body:

```json
{"model": "gpt-6.1-terra", "instructions": "...", "input": "...", "max_output_tokens": 200, "store": false,
 "reasoning": {"effort": "none"},
 "text": {"format": {"type": "json_schema", "name": "connectivity_check", "strict": true, "schema": {...}}}}
```

Timeouts: connect 10 s, read 60 s (profile). Response bodies above 2 MB are rejected. No automatic retries.

## Model (profile `openai`)

| | |
|---|---|
| Model | `gpt-6.1-terra` (Responses and Chat Completions; structured outputs; reasoning effort `none`..`max`) |
| Why | OpenAI's model for "clear, natural writing" — the later journalist workload; the smoke test costs < $0.003 |
| Prices (per 1M tokens) | input $1.00 · cached input $0.05 · cache writes $1.25 · output $5.00; >272K-token prompts 2x input, 1.5x output |
| Limits | context 1,050,000 · max input 922,000 · max output 128,000 tokens |
| Profile caps | 4,000 input / 1,200 output tokens per request, 60 s, 0 retries |
| Pricing checked | 2026-11-13, https://developers.openai.com/api/docs/models/gpt-6.1-terra |
| Alternative | `gpt-6-luna` ($0.10 / $0.50): cheapest, for high-volume classification |

Prices are data in `provider_profiles.config_json.pricing`. A request whose model has no complete pricing is
refused before anything is sent.

## Output handling

1. HTTP status is mapped first (see below). 2. The body must parse as JSON; otherwise the cost is unknown.
3. `status` must be `completed` (`incomplete` → rejected with its reason). 4. A `refusal` content part → rejected.
5. Exactly one `output_text` part. 6. It must be JSON. 7. It is validated again in Python against the schema
(types, enums, required, no extra properties, local `x-minLength`/`x-maxLength`, no unexpected nulls). Usage
(`input_tokens`, cached, cache writes, `output_tokens`, reasoning) is recorded even when the output is rejected,
because the tokens were billed.

## Errors

| Situation | Recorded as | Cost | Blocks further calls |
|---|---|---|---|
| Key missing | nothing sent, no record | — | no |
| Connection could not be opened | `failed` / `connection_failed` | zero | no |
| 401 / 403 | `failed` / `authentication_failed` | zero | no |
| 429 rate limit | `failed` / `rate_limited` | zero | no |
| 429 billing (`insufficient_quota`, `credit_balance_exhausted`, spend limits) | `failed` / `quota_exhausted` | zero | no |
| 503 overloaded | `failed` / `provider_unavailable` | zero | no |
| Other 4xx | `failed` / `invalid_request` | zero | no |
| Read timeout, connection lost after sending, other 5xx | `outcome_unknown` | unknown (reservation kept) | **yes, until reconciled** |
| 200 with unparseable body or without usage | recorded, cost unknown | unknown | **yes, until reconciled** |
| 200 with refusal / incomplete / invalid JSON / schema violation | `failed` | actual | no |

## Credentials

Read from the environment variable named by `auth_ref` at call time. Never stored in the database, logged,
printed, rendered or included in errors (the exact value and anything shaped like `sk-...` or `Bearer ...` is
replaced by `[REDACTED]`). Status output and the Control Center show only *present* or *missing*.

### Configure the key locally (Windows)

1. Start menu → "Edit environment variables for your account".
2. Under *User variables* → **New…** → name `OPENAI_API_KEY`, value: the key. OK.
3. Close and reopen VS Code and every terminal (running processes do not see the new variable).
4. `python -m event_universe web providers status` → `"credential": "OPENAI_API_KEY present"`.

Do not use `setx` (the key would remain in the shell history) and do not put the key in any file in the project.

## Smoke test

`python -m event_universe web providers openai test` — one request with a neutral prompt; expects
`{"status": "ok", "language": "da", "message": "<short Danish sentence>"}`. It reports authentication, model,
application and provider request ids, tokens, cost and remaining budgets; it creates no content. A second run is
refused unless `--again` is passed. If the outcome is ambiguous, stop and reconcile (see the budget document).

## Activation and agents

`web providers openai activate` (requires a successful smoke test) only marks the profile available; it never
changes a route. Agent use is blocked by `ai_authorizations.agent_calls = 0`, enforced by a trigger, the registry,
`set_route` and the provider's agent path. Lifting it is Phase 7.2 work and requires a reviewed migration.

## Commands

```
web providers [status]                       states, routing, credential presence (no network)
web providers openai test [--again]          the paid connectivity test
web providers openai activate | disable
web providers usage [--limit N]              ledger: ids, tokens, costs, errors
web providers budget [--lower KEY USD]       ceilings can only go down
web providers reconcile ID --cost USD --note TEXT
```
