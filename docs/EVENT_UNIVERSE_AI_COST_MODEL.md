# Event Universe — AI cost model

Prices checked 2026-11-13 (OpenAI model pages). Standard processing, USD per 1M tokens.

| Model | Input | Cached input | Cache writes | Output |
|---|---:|---:|---:|---:|
| `gpt-6.1-terra` (configured) | 1.00 | 0.05 | 1.25 | 5.00 |
| `gpt-6-luna` (alternative) | 0.10 | 0.01 | 0.125 | 0.50 |

Prompts above 272K input tokens: 2x input/cache rates and 1.5x output for the whole request (never reached with the
profile caps). Reasoning tokens are billed as output and count against `max_output_tokens`. ChatGPT subscriptions
and API billing are separate.

## Per request (gpt-6.1-terra)

| Request | Input cap | Output cap | Worst case (reserved) | Typical |
|---|---:|---:|---:|---:|
| Smoke test | 1,000 | 200 | $0.00225 | ~$0.0003 (≈150 in / 30 out) |
| Profile maximum | 4,000 | 1,200 | $0.011 | — |

## Phase 7 envelope

- Phase 7.1 tests: ceiling $0.10 → at least 44 smoke tests by worst case; one is planned.
- Phase 7 total: $2.00 → about 180 maximum-size requests by worst case.
- Indicative journalist article (Phase 7.2+, not authorized): ~3,000 input + ~1,000 output tokens ≈ $0.008 with
  gpt-6.1-terra, ≈ $0.0008 with gpt-6-luna. Per-request ceiling $0.05.

These figures are estimates for planning; the ledger (`ai_requests`) records the actual cost of every request.
