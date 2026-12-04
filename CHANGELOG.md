# Changelog

## v1.5.0 candidate

Changes through patch 0038 are pending the combined Spark run. The linked reports include earlier
measurements and contributor results for their own builds.

| Patch | Change | Issue or PR |
| --- | --- | --- |
| 0029 | Reset quote and backtick parity at newlines, preserve legal speculative thinking closes, and size tables to the target vocabulary. | #30, #45 part 1 |
| 0030 | Preserve shared-prefix list copies, scale thinking repetition thresholds, and add per-detector switches and optional visible stop reporting. | #24, #33, #34, #43 |
| 0031 | Honor explicit reasoning budgets in Chat Completions and Messages and reject invalid placement or values. | #35, #37 |
| 0032 | Restore the 1024-row Flash-Next MoE model cutoff while keeping W3 dispatch at 256. | #40 |
| 0033 | Discount separated thinking n-grams copied from the prompt, including token merges at their edges. Keep detecting contiguous loops that outgrow the source. | #24, #33, #43 |
| 0034 | Clamp explicit thinking budgets to the effective total output cap. | #35 |
| 0035 | Optionally omit structured reasoning from Chat Completions and Messages responses, including streams. | #36 |
| 0036 | Toggle thinking fence parity only at line start, with optional indentation, in committed state, eager sampling, and speculative verification. | #45 part 2 |
| 0037 | Rescue EOS after a forced thinking close only while the visible answer is empty or whitespace-only. | #47 |
| 0038 | Optionally mask EOS inside an open visible tool call, line-start fence, or inline backtick span. | #45 part 3 |

The [v1.5 draft release notes](notes/v15-pr28-body.md) list the settings and the decisions for
#25, #31, #37, #38, #39, #41, and #42. The [Spark run instructions](tools/README.md) cover
the full validation matrix and how to resume it.
