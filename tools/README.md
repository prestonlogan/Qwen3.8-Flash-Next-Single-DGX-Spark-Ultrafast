# v1.5 Spark validation run

Use a reserved Spark with the model cache populated, a working serving stack to restore, and a free
loopback port (default 18889). `tool-eval-bench` must be on PATH. The paired #40 run expects
`3.1.1.dev4+ga53ff61de`. The kit records the original image and service, takes
`flock /tmp/spark-gpu.lock`, and aborts after two consecutive `MemAvailable` checks below 12 GiB.
It keeps receipts, stopped serving containers, images, and caches.

```sh
tools/v15_spark_run.sh --dry-run --out ./results/v15-guard-followups
tools/v15_spark_run.sh --out ./results/v15-guard-followups \
  --lcb-items /absolute/path/lcb_v6_gate2_40.jsonl \
  --lcb-data-dir /absolute/path/lcb-release-v6 \
  --lcb-repo /absolute/path/LiveCodeBench
```

Resume with the same arguments plus `--resume`. Each successful step has a completion receipt. Failed
or interrupted steps keep their old attempt directory and start a new attempt. The kit restores and
smoke-tests the serving stack at exit. A pending restoration is recovered on the next invocation.
See `summary.md`, `summary.json`, and each step’s result files in the output directory.

## LiveCodeBench inputs

Use the exact `lcb_v6_gate2_40` set from Ted’s comparison. Supply a 40-line JSONL with a distinct
`question_id` and the verbatim user `prompt` on each line. The report thread identifies the set but
does not publish the manifest. Supply the corresponding release-v6 fixture shards, including
`test6.jsonl` and any earlier shards needed for those IDs. A missing manifest blocks the LCB steps and
the other checks continue. [Ted’s comparison](https://github.com/prestonlogan/Qwen3.8-Flash-Next-Single-DGX-Spark-Ultrafast/pull/45#issuecomment-7415750189)

Use LiveCodeBench at `28fef95ea8c9f7a547c8329f2cd3d32b92c1fa24` and a local CPU-only grader image
with Python, NumPy and tqdm (default `fnab-grader`, override with `--lcb-grader-image`). The grader
runs without network access and with read-only fixture and generation mounts. Each arm uses the
same prompts, one request at a time, thinking on, xhigh, temperature 1.0, top-p 0.95, seeds 42–81,
and a 32,768-token cap by default. The report gives accuracy, input and output tokens, server decode
tok/s where logged, end-to-end tok/s, and length-cap counts. The FP32 versus default-final comparison
isolates the SSM setting. The all-expert arm measures the additional routing change on FP32.

## Estimated Spark time

These are planning estimates with local weights and a mostly warm build cache. First-use kernel
compilation and length-limit hits can extend the run. The historical arm uses v1.4.0 at `cb63804`
with its own launcher.

| Step | Estimated time |
| --- | --- |
| Build final image, patches 0001–0038 | 5–90 min |
| Greedy repeatability, loop and c8 quality suite | 25–60 min |
| Tool-eval hard mode | 4–15 min |
| Speed bench, including image and four-client cells | 3–15 min |
| #40 pair rounding at 1024 | 15–50 min |
| #40 pair rounding at 256 | 15–50 min |
| #24 five lists and five essays per profile | 45–120 min |
| #33 six agent tasks, three effort levels, three repeats | 90–225 min |
| #45 inline fence, guard off and on | 4–15 min |
| #47 short answers after forced close | 2–10 min |
| Check LiveCodeBench inputs and grader | 1–5 min |
| Build v1.4.0 control | 5–90 min |
| LCB v1.4.0 fast | 2–8 h |
| LCB final fast | 2–8 h |
| LCB final FP32 SSM | 2–8 h |
| LCB final FP32 SSM and full expert routing | 2–8 h |

The #47 result is inconclusive if the server does not force a thinking close during the replay.
