# Issue #37 · Options for missing writes

The Go LeaseQueue turn reached its output cap before emitting a write. In Python RelayPlan, the
agent never planned the required writes. Treat them as separate failure modes and score the final
workspace with the original public and hidden tests. [Diagnosis](https://github.com/prestonlogan/Qwen3.8-Flash-Next-Single-DGX-Spark-Ultrafast/issues/37#issuecomment-7362432209)

| Option | Code location | Risk | Spark test |
| --- | --- | --- | --- |
| Increase the per-turn output allowance on implementation turns | The agent client where it sends `max_tokens` for Chat Completions or Messages. Hibana parses the total cap in `hibana/api/validation.py` and `hibana/api/server.py`. | Longer turns use more context, time, and memory. The model can spend the extra budget reasoning. | Replay the Go implementation turn at 8,192 and at a larger cap with the same prompt and seed schedule. Record length stops, the first valid write, wall time, and public and hidden test results. |
| Reserve tokens on a deliberate write turn | The client sends an explicit `thinking_budget` with its named write tool. Hibana’s `hibana/engine/think_close.py` can force the thinking close. The optional named-tool default is in `patches/variants/forced-tool-thinking-budget.patch`. | A small budget can cut useful reasoning or select the wrong implementation. It helps only once the client selects the tool. | Replay the Go turn with and without a 512-token reasoning budget at the same 8,192 total. Compare write arguments, resulting files, and tests. Run other named-tool turns to check for malformed or premature writes. |
| Check required files before the agent reports completion | The agent client’s finalization or worker-handoff path, where it can list expected workspace files and rerun tests. | A false checklist failure can cause extra turns or overwrite correct files. The client needs a reliable list of required files. | Rerun Python RelayPlan with the same three-client setup. Check whether the client detects the missing module, issues an appropriate write in a bounded follow-up turn, and passes the original tests. |

All three options are pending a Spark run with the original workspace fixtures.
