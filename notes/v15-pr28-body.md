# v1.5.0 draft release notes for PR #28

This candidate adds patches 0029–0038 to Hibana `d474b74d` and uses image tag
`hibana-flashnext-vision:v15-guard-followups-v3`. The combined GPU validation is **pending Spark run**.
See the [changelog](../CHANGELOG.md) for the patch-by-patch changes.

## Guard and API changes

- Patch 0029 handles newline reset and full vocabulary coverage for thinking close. Patch 0036
  distinguishes an inline triple backtick mention from a Markdown fence at the start of a line.
  Both handle speculative verification. (#30, #45)
- Patches 0030 and 0033 preserve shared-prefix lists and discount restatements of prompt spans in
  long reasoning. Real loops remain eligible to stop. The ordinary-prose comparison and the
  long-output and agent-effort runs are **pending Spark run**. (#24, #33, #34, #43)
- Patches 0031 and 0034 honor reasoning budgets and cap them at the total output limit. Effort
  selects template instructions. The HTTP and engine regressions are covered on CPU. Live
  reproduction is **pending Spark run**. (#35)
- Patch 0035 can suppress structured reasoning in responses. Model reasoning can still contain
  prompt text, and visible answers and tool arguments can still disclose it. A deployment smoke
  check is **pending Spark run**. (#36)
- Patch 0037 lets a valid short answer terminate after a forced thinking close and keeps the rescue
  for an empty answer. Patch 0038 adds opt-in EOS masking for unfinished visible markup. The inline
  fence and short-answer replays are **pending Spark run**. (#45, #47)

## Settings

| Setting | Default | Behavior |
| --- | --- | --- |
| `HIBANA_VISIBLE_EOS_GUARD` | `0` | Set to `1` to mask the two EOS tokens inside visible tool calls, line-start fences, or inline backtick spans. Triple backticks are excluded from inline parity. |
| `HIBANA_OMIT_REASONING` | `0` | Set to `1` to omit structured reasoning fields and blocks, including in streams. |
| `HIBANA_REPORT_REPETITION_STOP` | `0` | Set to `1` to report a visible guard stop as `repetition`. |
| `HIBANA_THINK_GUARD` | `1` with fast v1.1 tuning, engine fallback `0` | Global switch for the repetition and thinking-budget guard. |
| `HIBANA_TG_*_ENABLED` | `1` per detector | Set an individual detector to `0`. |
| `HIBANA_TG_LONG_THINK_MIN_TOKENS` | `512` before scaling | Minimum thinking length for the long low-novelty detector. |
| `HIBANA_TG_PROMPT_EDGE_TOKENS` | `2` | Match copied thinking n-grams despite tokenizer merges at a prompt span’s edges. |
| `HIBANA_MOE_PAIR_BF16_ROWS` | `1024` | Set to `256` to reproduce patch 0023’s model cutoff in the paired #40 run. |
| `SMOOTH_STREAMING` | `0` | Yield early when one request remains in prefill and other requests are decoding. |
| `V15_FORCED_TOOL_BUDGET_VARIANT` | `0` | Optional build for named-tool thinking budgets. `HIBANA_FORCED_TOOL_THINKING_BUDGET` is unset by default. |

## Other release decisions

- #25 keeps the tuned split-K entry. The warm matrix also failed on v1.0.0, and TC-87 alone passed
  10/10 on v1.0.0 and v1.1.1. The broader throughput score and Slovak speed remain open.
  [TC-87 retest](../bench/v15-fix-retests/TC87-CHANGES.md)
- #31 is covered by patch 0028, which masks empty attention partials. The earlier candidate had
  zero reproductions across ten boots. The final image is **pending Spark run**. [Diagnosis](../docs/v15-drafts.md#31--nans-when-sparse-attention-batches-mix-prompt-lengths)
- #37 has distinct Go output-limit and Python planning failures. The optional forced-tool budget
  remains available, with write recovery **pending Spark run**. [Issue #37 options](issue37-options.md)
- #38 reproduced with long concurrent prefills on both releases. Speed effects from
  `SMOOTH_STREAMING=1` in the reported three-client lane are **pending Spark run**.
  [Several clients at once](../README.md#several-clients-at-once)
- #39 and #42 document the past exact-profile comparison and its limits. The candidate’s default
  fast tuning scored lower than fast with exact acceptance on that pentest workload.
  [Exact-profile results](../docs/exact-profile-results.md)
- #40 pairs the 1024- and 256-row cutoffs on the same image and measures uncached TTFT. That comparison
  is **pending Spark run**. #41 and PR #46 can be evaluated for a later release without altering the
  v1.5 profile defaults.

## Credit

Thank you Chaos2522 for PR #45, and tedinoue and Cal for the work in Ted’s fork. Ted reported
LiveCodeBench v6 improving from 26/40 to 37/40 on that fork with the line-start fence change and
the accompanying fence expiry. The v1.5 candidate’s four-arm comparison is **pending Spark run**.
[PR #45 and Ted’s results](https://github.com/prestonlogan/Qwen3.8-Flash-Next-Single-DGX-Spark-Ultrafast/pull/45#issuecomment-7415750189)
[tedinoue/hibana@6333ca36](https://github.com/tedinoue/hibana/commit/6333ca36)
