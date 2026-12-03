# Event Universe — AI provider assessment

Date: 2026-11-13 (Phase 3.0). Status: **no AI provider is active.** Event Universe runs its agents in
deterministic no-AI mode until the owner approves a provider.

Facts marked ✔ were read from the authoritative EventCPH code (`Eventcphlocal/Eventcph-main`, read
only, nothing modified) or from GitHub's documentation on 2026-11-13. Facts marked ⚠ are inferences.
No credentials were opened or copied.

## 1. How EventCPH runs AI unattended today

```mermaid
sequenceDiagram
    participant W as Cloudflare Worker (eventcph-admin, cron + D1)
    participant G as GitHub API
    participant A as GitHub Actions (mr-juul/Eventcph)
    participant C as Copilot CLI
    W->>G: workflow_dispatch copilot-qualification.yml {editorial: jobId} (GitHub App token)
    G->>A: start job "editorial" (ubuntu-latest, 12 min)
    A->>W: POST /runtime/jobs/{id} {operation:start} (GitHub OIDC token)
    W-->>A: versioned agent instructions + input data
    A->>C: copilot --no-ask-user --output-format=json --max-ai-credits=30 ... (prompt on stdin)
    C->>C: tools: only eventcph_research(search, fetch_page) MCP
    A->>W: heartbeat every 30 s (can stop the run)
    A->>W: POST result {state, output, sources, usage}
    A->>G: upload artifact result.json (1 day)
```

| Topic | Finding |
|---|---|
| Trigger | ✔ `.github/workflows/copilot-qualification.yml`, `workflow_dispatch` with inputs `qualification` or `editorial` (job id). It is dispatched by the `eventcph-admin` Cloudflare Worker through a GitHub App installation token. |
| Repository guard | ✔ Every job is conditioned on `github.repository == 'mr-juul/Eventcph' && github.ref == 'refs/heads/main'`. |
| Authentication for AI | ✔ The workflow's own `github.token`, with the job permission `copilot-requests: write` ("included-seat authentication"). No PAT and no API key. The account owning the repository must have a Copilot entitlement. |
| Other permissions | ✔ `contents: read`, `id-token: write` (OIDC token for the callback to the worker). |
| Runtime | ✔ Ubuntu runner, Node 24, `npm install` of the pinned `@github/copilot` 1.0.107 (`admin/runtime/package.json`). |
| Invocation | ✔ `admin/runtime/copilot-cli.mjs`: `--no-ask-user --output-format=json --max-ai-credits=30 --additional-mcp-config=@mcp.json --available-tools=eventcph_research --allow-tool=eventcph_research --disable-builtin-mcps --deny-tool=shell --deny-tool=write --deny-tool=read`. The prompt is piped on stdin. |
| Limits | ✔ 30 AI credits per call; CLI killed after 8 min; job timeout 12 min (qualification 6 min); prompt ≤ 450 KB; stdout ≤ 6 MB; one run at a time (`concurrency` group, no cancel). ✔ The runtime prompt states a shared Copilot budget of 100 USD/month enforced by GitHub. |
| Tools | ✔ Only a local MCP server `research.mjs` with `search` (Bing RSS/GDELT) and `fetch_page`. It allows only public HTTPS addresses, max 3 redirects, 1 MB, and keeps a source ledger. Shell, file read and file write are denied. |
| Results | ✔ JSONL events from the CLI. The last `assistant.message` must be a JSON object `{status: complete|hold|reject, summary, …}`. Usage comes from `session.usage_checkpoint.accountingSnapshot` (`totalNanoAiu`, per-model tokens and requests). Results are POSTed to the worker (stored in D1) and kept as a 1-day artifact. |
| Failure policy | ✔ No automatic AI retry. Failure, timeout or a credit limit marks the job failed. Qualification needs the marker `EVENTCPH_COPILOT_RUNTIME_OK` and zero error events. |

## 2. Can Event Universe reuse it?

**Not directly, and not without modifying EventCPH. It must not be modified, so it will not be reused
as is.**

1. The workflow refuses to run outside `mr-juul/Eventcph`. The callback endpoint, OIDC claims, agent
   paths (`.github/agents/*.agent.md`) and prompt text are EventCPH-specific.
2. Dispatching EventCPH's workflow would run EventCPH's editorial job against EventCPH's worker and
   D1. It would also spend EventCPH's shared Copilot budget without EventCPH's accounting knowing.
3. The local PC has no Git, no Node.js and no repository. Hosting an equivalent workflow needs a
   GitHub repository for Event Universe, which the owner has deferred.

**What *is* reusable is the pattern.** Event Universe implements it independently:

- a versioned agent instruction hash
- prompt input passed as DATA, never as instructions
- `--output-format=json` with a strict output contract
- a credit cap and denied shell/read/write tools
- usage parsed from `session.usage_checkpoint`
- no automatic AI retry after the model has run

## 3. GitHub Copilot entitlement — what is and is not assumed

- ✔ GitHub docs: Copilot CLI consumes **AI credits based on tokens processed**, and the amount varies by
  model. Larger context windows and higher reasoning consume more.
- ✔ Programmatic use (`copilot -p …`, `--no-ask-user`) is a documented interface. Tool access is
  controlled with `--allow-tool` / `--deny-tool`, and deny always wins.
- ✔ The CLI runs on Windows (PowerShell), but installation uses npm/WinGet/script. **Node.js is not
  allowed** in this phase, so the CLI is not installed.
- **Not assumed:** that a Copilot Pro subscription grants an unrestricted API. There is no general
  "Copilot API" key. Access is through the CLI (or the Actions `copilot-requests` permission),
  limited by the plan's credits and the account's budget settings. Overages may be billed.
  **Every Copilot use therefore counts as a potentially paid provider** and needs explicit owner
  approval (`EVENT_UNIVERSE_AI_APPROVED`).

## 4. Decision for Phase 3

| Provider | Implementation | Status |
|---|---|---|
| `none` (deterministic) | Agents run their deterministic logic. AI-only steps wait. Nothing is presented as AI output. | **active default** |
| `mock` | Scripted responses with recorded fake usage, for automated tests only. Refused unless `EVENT_UNIVERSE_TEST_PROVIDER=1`. | tests only |
| `copilot-cli` | Local subprocess adapter mirroring EventCPH's safety flags. Prompt via stdin, JSON events parsed, usage from `session.usage_checkpoint`, timeout and output caps. | implemented; **unavailable** (CLI not installed, needs owner approval) |
| `copilot-actions` | Adapter for an Event Universe-owned repository and workflow: dispatch, then poll the run, then download the artifact. Pull model, so no public callback endpoint is needed on the PC. A workflow template ships in `deploy/github/`. | implemented; **unavailable** (no repository or token) |
| OpenAI API and others | The provider interface allows them; not implemented (paid, not approved). | future |

Availability is checked by `provider health`, and every check is recorded. When a configured provider
is unavailable, AI tasks stay queued in state `waiting` with the reason. **They are never completed
with simulated output.**

## 5. What the owner must decide to activate real AI

The options are listed in order of effort.

1. **Local Copilot CLI.** Install the CLI (needs Node.js or WinGet) and log in with the Copilot
   account. Then set:
   - `EVENT_UNIVERSE_AI_PROVIDER=copilot-cli`
   - `EVENT_UNIVERSE_AI_APPROVED=copilot-cli`
   - optionally `EVENT_UNIVERSE_COPILOT_MODEL`

   Then run the manual provider test (`python -m event_universe provider test --provider copilot-cli`).
   Cost: plan credits and possible overage.
2. **Event Universe repository plus Actions.** Create the private repository. Copy
   `deploy/github/event-universe-agent.yml` to `.github/workflows/`, and create a fine-grained PAT with
   `actions: read/write` on that repository only. Then set:
   - `EVENT_UNIVERSE_AI_PROVIDER=copilot-actions`
   - `EVENT_UNIVERSE_COPILOT_REPO=owner/repo`
   - `EVENT_UNIVERSE_GITHUB_TOKEN`
   - `EVENT_UNIVERSE_AI_APPROVED=copilot-actions`

   This mirrors EventCPH without touching it, and keeps a separate budget.
3. A paid API provider (OpenAI or other). This needs a new adapter and explicit approval.
