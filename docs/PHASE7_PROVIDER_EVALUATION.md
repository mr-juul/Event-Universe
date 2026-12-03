# Phase 7.0 provider evaluation

Status: **evaluation only.** No provider was activated and no AI call was made. No API key was created, no
credential was requested and nothing was purchased. All profiles in `provider_profiles` stay inactive.

Sources: official documentation fetched on 2026-11-13 (links at the end). Prices and plans change; re-check them
before approval.

## 1. What the architecture needs from a provider

The ten agents call `ctx.ai(instructions, data, schema)` through `ProviderManager` / `ProfiledProvider`. A provider
therefore has to accept one prompt and return **one JSON object** matching a schema. It must not use tools, files,
the shell or the web: research fetching stays in Event Universe's own `PageReader`.

It must also run **unattended** from the Windows scheduled task, report usage (tokens or credits) per call, and fail
cleanly so that the existing rule "provider failure → wait or fail, never fake content or approve" holds.

Python stdlib only, no Node.js, no Git, local Windows.

## 2. Options examined

### A. GitHub Copilot Pro via Copilot CLI (existing subscription)

| Aspect | Finding |
|---|---|
| Integration | `copilot -p "<prompt>" -s --no-ask-user --model <m>` as a subprocess. The CLI is officially documented for scripts and CI ("Running GitHub Copilot CLI programmatically"). Event Universe already has `CopilotCliProvider` and an event-stream parser. |
| Installation | `winget install GitHub.Copilot` (no Node.js needed; npm is the alternative). **Windows prerequisite: PowerShell 6 or later.** This machine has Windows PowerShell 5.1, so PowerShell 7 would have to be installed first. |
| Authentication | OAuth login stored in Windows Credential Manager, or a fine-grained PAT with the **Copilot Requests** permission in `COPILOT_GITHUB_TOKEN`. Classic PATs are not supported. |
| API? | No public HTTP model API. The CLI is the programmatic surface. GitHub Models, the former HTTP inference API, was **retired on 30 July 2026**. |
| Unattended execution | Supported by documentation (programmatic mode, CI examples). It is an *agent* tool: it must be run with no tools allowed, in an empty working directory, with `--no-ask-user`. |
| Cost model | Usage-based "GitHub AI Credits" (1 credit = $0.01): tokens priced per model. Copilot Pro is $10/month and includes 1,000 base credits plus a 500 flex allotment (1,500 total). Beyond that you can set a budget for extra usage, or set a $0 budget with "stop usage when budget limit is reached" so you are never charged extra. |
| Shared allowance | The same 1,500 credits pay for the owner's own Copilot use (VS Code chat and agent sessions such as this one). Production would compete with development work. |
| Rate limits | Not published as numbers; "rate limits are in place". Automated or high-volume use is explicitly mentioned as a reason to adjust usage. |
| Models | Pro includes e.g. GPT-6.1 Terra ($1 / $5 per 1M input/output tokens), Claude Sonnet 5.5 ($2 / $10), GPT-6 Luna ($0.10 / $0.50) and Gemini 3.8 Flash. Pro+ is needed for the most expensive frontier models. |
| Context | 200K–272K+ tokens depending on the model; ample. |
| Overhead | Each CLI call carries the agent's own system prompt and tool definitions as input tokens, which are billed. The size is unknown until measured, so the cost per call is higher than a raw API call with the same prompt. |
| Structured output | No schema enforcement. JSON is requested in the prompt and validated by Event Universe (`parse_output` + schema checks). |
| Request IDs / usage | Usage is visible per session (`/usage`) and in the event stream when available. There is no stable per-request ID contract. |
| Reliability | Depends on a CLI binary that updates often and on GitHub service rate limits. Medium for unattended production. |
| Privacy | Prompts go to GitHub and model vendors under the Copilot terms. Some models retain data (the docs note retention for certain Anthropic models). Event data is public; no personal data beyond organiser names. |
| Usage restrictions | Copilot is positioned as a software-development assistant. Using it as a **content-generation backend for a publication pipeline is not described anywhere in the documentation**. Whether the owner's individual Pro licence permits this must be confirmed by the owner against the GitHub Terms / Copilot product terms. **We cannot confirm it is legally permitted.** |
| Suitability | Technically workable for a small pilot at **no additional cost** if the budget is set to $0. Weak for sustained autonomous production: shared allowance, unknown overhead and limits, and no schema guarantees. |

### B. GitHub Copilot via GitHub Actions (`copilot-actions` profile)

Requires a GitHub repository, workflows and Git. That is **excluded by the project rules** (no Git) and resembles
the EventCPH workflow, which must not be reused. **Not viable.**

### C. GitHub Models HTTP API

**Retired 30 July 2026.** The playground, catalogue, inference API and BYOK are no longer available. **Not viable.**

### D. OpenAI API (direct, pay as you go)

| Aspect | Finding |
|---|---|
| Integration | HTTPS JSON API; callable with Python `urllib` (stdlib). Needs a new provider kind, `openai-api`, in a migration. |
| Authentication | API key from an API organisation, held in an environment variable and referenced by name (`auth_ref`), never stored in the database. |
| API? | Yes, documented for server-side, unattended use. |
| Cost model | **Separate billing from any ChatGPT subscription** (OpenAI: "ChatGPT and the API platform have separate billing systems"). Prepaid credits are possible; auto-recharge can be left off, so spending cannot exceed the prepaid amount. Current list prices per 1M tokens: GPT-6 Luna $0.10 in / $0.50 out; GPT-6.1 Terra $1 / $5; GPT-6.1 Sol $2 / $10. The Batch mode costs −50 % but is asynchronous. |
| Rate limits | Published per account usage tier; ample for 5–50 articles per day. |
| Models | Selectable per call. A cheap model can serve SEO/GEO/enrichment and a stronger one the journalist and the Editor-in-Chief review. |
| Context | 272K+ tokens. |
| Structured output | Supports JSON-schema-constrained output, which fits `DRAFT_SCHEMA` and `EIC_AI_SCHEMA` directly. |
| Request IDs / usage | Every response carries a request ID and exact token usage, so `provider_calls` can record the real cost per call. |
| Reliability | High; status page; clear error classes (rate limit, server, auth, invalid request). |
| Privacy | Inputs leave the machine. OpenAI states that API data is not used for training by default and is retained for a limited period for abuse monitoring. The owner should verify the current data-usage policy before approval. |
| Usage restrictions | Content generation is a standard API use under OpenAI's usage policies. Published material should not imply human authorship where none exists. Phase 7 does not publish anything. |
| Suitability | Best technical fit for unattended, schema-bound, auditable production. **Needs a new paid account (small cost).** |

### E. Azure AI Foundry (Microsoft)

GitHub recommends it for former GitHub Models users. Token-priced like D, but it needs an Azure subscription,
resource setup and more configuration, with an EU data-residency option. No advantage over D for a single local
pilot unless the owner already has Azure credits. **Viable, not recommended now.**

### F. Local model (e.g. Ollama with an open-weight model)

| Aspect | Finding |
|---|---|
| Integration / auth | Local HTTP on loopback, no key, no data leaves the machine. |
| Cost | No per-call cost, but a large one-time download and heavy CPU/GPU load on this PC. |
| Quality | Small models that run on a typical laptop are markedly weaker at fluent Danish journalism and at strict fact discipline. A strong local model needs a capable GPU (not established on this machine). |
| Reliability / speed | Slow on CPU; the scheduler would compete with normal PC use. |
| Suitability | Meaningful only for privacy-critical work or offline fallback. **Not recommended for the quality goal.** |

## 3. Comparison matrix

| | A Copilot CLI (Pro) | B Copilot Actions | C GitHub Models | D OpenAI API | E Azure AI Foundry | F Local model |
|---|---|---|---|---|---|---|
| Available now | Yes (after PowerShell 7 + CLI install) | Excluded (Git) | Retired | Yes (new account) | Yes (Azure account) | Yes (install) |
| Programmatic, unattended | Documented | — | — | Designed for it | Designed for it | Yes |
| Extra cost | **$0** if budget capped at $0 | — | — | Pay-per-token (pilot well under $2) | Pay-per-token | $0 (hardware) |
| Uses existing subscription | **Yes** (shared with dev use) | — | — | No | No | — |
| Schema-enforced JSON | No (prompt + validation) | — | — | **Yes** | Yes | Partial |
| Exact usage per request | Partial | — | — | **Yes** | Yes | Yes |
| Published rate limits | No | — | — | Yes | Yes | n/a |
| Danish editorial quality | High (frontier models) | — | — | High | High | Low–medium |
| Terms clearly fit the use | **Unclear; owner must confirm** | — | — | Yes | Yes | Yes (model licence) |
| Privacy | GitHub + model vendor | — | — | OpenAI | Microsoft (EU option) | Local |
| Fit with existing code | `CopilotCliProvider` exists | — | — | New provider kind | New provider kind | New provider kind |

## 4. Existing subscriptions versus separate billing

- **Copilot Pro (existing):** usable only through Copilot CLI. It consumes the same 1,500 monthly AI credits as
  the owner's normal Copilot use. With a $0 extra-usage budget and "stop usage when budget limit is reached", it
  can never cost more than the $10 subscription; production simply stops when credits run out. Whether
  automated content generation is within the licence terms is **not confirmed**.
- **ChatGPT Plus/Pro (if held):** does **not** include API access. API usage is billed separately; OpenAI notes that
  some subscriptions may come with promotional API credits.
- **OpenAI API, Azure:** always separate, metered billing.

## 5. Estimated cost of the pilot (5–10 articles)

These are assumptions, not measurements. Per article: about 6 model calls (enrichment, journalist, SEO, GEO,
Editor-in-Chief review, plus one revision on average), about 4,000 input tokens and 1,200 output tokens each.

| Route | Model | Per article | 10-article pilot |
|---|---|---|---|
| D OpenAI API | GPT-6.1 Terra ($1/$5) | ≈ $0.06 | ≈ $0.60 |
| D OpenAI API | GPT-6.1 Sol ($2/$10) | ≈ $0.12 | ≈ $1.20 |
| D mixed | Luna for SEO/GEO/enrichment, Terra for writing/review | ≈ $0.04 | ≈ $0.40 |
| A Copilot CLI | GPT-6.1 Terra + unknown CLI overhead (assume +10K input/call) | ≈ $0.12 → 12 credits | ≈ 120 of 1,500 credits |

Ongoing (assumption): 5 articles a day ≈ 150 per month ≈ $6–18 per month on route D. On route A that would use
most or all of the Pro allowance.

## 6. Recommendation

**Recommended: D, the OpenAI API with prepaid credits and auto-recharge off.**

- **Supported use:** it is the only viable option that is documented for unattended server-side use with
  schema-enforced output, request IDs and exact per-call usage. The editorial engine and the cost monitoring
  (Phase 7.4) depend on these.
- **Pilot setup:** a GPT-6.1 Terra or mixed model setup, a $5 prepaid balance as a hard ceiling,
  `max_ai_calls_per_day` set low, and per-role routing that starts with the journalist and the Editor-in-Chief
  review.
- **Cost:** the expected pilot cost is under $2.
- **Separation:** it does not compete with the owner's Copilot development allowance, and it avoids the unresolved
  licence question.

**Alternative if no additional billing is acceptable: A, Copilot CLI under the existing Pro subscription.** This
requires all of the following:

1. The owner confirms that the GitHub terms permit this use.
2. PowerShell 7 and Copilot CLI (WinGet) are installed.
3. Authentication uses OAuth (Credential Manager) or a fine-grained PAT with only "Copilot Requests".
4. The extra-usage budget is set to $0 with stop-at-limit.
5. Calls run with no tools in an empty working directory.
6. The CLI overhead is measured in one dry call before the pilot.

Existing code (`CopilotCliProvider`) covers most of this route.

**Not recommended:** Copilot Actions (needs Git and mirrors EventCPH), GitHub Models (retired), Azure (no
advantage now) and a local model (quality).

## 7. What approval is needed

Please choose one:

1. **Approve D:** the owner creates an OpenAI API organisation and prepaid balance and puts the key in an
   environment variable (never in chat or the database). Event Universe adds the `openai-api` provider kind
   (Phase 7.1) and activates it only for the pilot roles, within the budget.
2. **Approve A:** the owner confirms the licence question, installs PowerShell 7 and Copilot CLI, logs in, and sets
   the $0 budget.
3. **Neither:** production stays deterministic.

Until then, every role routes to `deterministic`.

## Sources

- GitHub Copilot plans: https://docs.github.com/en/copilot/get-started/plans
- Usage-based billing for individuals: https://docs.github.com/en/copilot/concepts/billing-and-usage/individuals/billing
- Usage limits: https://docs.github.com/en/copilot/concepts/billing-and-usage/individuals/usage-limits
- Models and pricing: https://docs.github.com/en/copilot/reference/copilot-billing/models-and-pricing
- Running Copilot CLI programmatically: https://docs.github.com/en/copilot/how-tos/copilot-cli/automate-copilot-cli/run-cli-programmatically
- Authenticating Copilot CLI: https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/authenticate-copilot-cli
- Installing Copilot CLI: https://docs.github.com/en/copilot/how-tos/copilot-cli/set-up-copilot-cli/install-copilot-cli
- GitHub Models retirement: https://docs.github.com/en/billing/concepts/product-billing/github-models
- OpenAI API pricing: https://openai.com/api/pricing/
- ChatGPT vs API billing: https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform
