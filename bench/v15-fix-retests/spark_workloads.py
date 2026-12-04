"""Workloads for the resumable v1.5 Spark run."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import statistics
import sys
import time

import retest
from spark_runner import mount, server, volume_args


GRADE_REV = "28fef95ea8c9f7a547c8329f2cd3d32b92c1fa24"
INLINE_FENCE = (
    "Write a 20-line Python function implementing Dijkstra shortest path inside a "
    "```python code block. Use a heap and return a dictionary of distances."
)
SHORT_ANSWERS = (
    ("C", "Which letter follows B in the English alphabet? Think through it in detail, then output only the letter."),
    ("#### 350", "Compute 18 * 19 + 8. Work through the arithmetic step by step in reasoning, "
                "then output the answer as #### followed by a space and the integer, with no other visible text."),
)


def read_items(path):
    with path.open() as source:
        rows = [json.loads(line) for line in source if line.strip()]
    if len(rows) != 40:
        raise ValueError("expected all 40 lcb_v6_gate2_40 prompts")
    items = [(str(row["question_id"]), row["prompt"]) for row in rows]
    if len({qid for qid, _ in items}) != 40 or any(not qid or not text.strip() for qid, text in items):
        raise ValueError("LiveCodeBench needs 40 distinct IDs and nonempty verbatim prompts")
    return items


def python_bench(kit, image, scripts, *, tuning="v1.1", extra_env=None, label="fast"):
    kit.args.tuning = tuning
    with server(kit, image, label, volume_args(kit), extra_env=extra_env) as container:
        for script, args, output in scripts:
            kit.run("env", f"HIBANA_URL=http://127.0.0.1:{kit.args.port}", "HIBANA_MODEL=local-ai", "API_KEY=",
                    f"TEST_CONTAINER={container}", "BENCH_ACCEPT=server", sys.executable,
                    retest.RECIPE / "bench" / script, *args, kit.out / output,
                    output=kit.out / (Path(output).stem + ".log"), timeout=10_800)
            json.loads((kit.out / output).read_text())
    return {"artifacts": [output for _, _, output in scripts]}


def quality(kit, image):
    deterministic = python_bench(kit, image, [
        ("quality-20261130/test1_lossless.py", (), "lossless-a.json"),
        ("quality-20261130/test1_lossless.py", (), "lossless-b.json"),
    ], tuning="v1.1-exact")
    # A second server uses the shipping fast tuning for the loops and c8 tests.
    result = python_bench(kit, image, [
        ("quality-20261130/test2_loops.py", ("candidate",), "loops.json"),
        ("quality-20261130/test4_throughput_c8.py", ("candidate",), "c8.json"),
    ], extra_env={"PARALLEL": "8"}, label="fast-c8")
    a, b = (json.loads((kit.out / name).read_text()) for name in deterministic["artifacts"])
    for data in (a, b):
        for row in data.values():
            for call in row.get("tool_calls") or []:
                call.pop("id", None)
    return {"artifacts": deterministic["artifacts"] + result["artifacts"],
            "matched_greedy_cases": sum(a[key] == b.get(key) for key in a), "greedy_cases": len(a)}


def speed(kit, image):
    result = python_bench(kit, image, [("bench.py", (), "speed.json")])
    result["median_tok_s"] = {key: row["median"] for key, row in json.loads((kit.out / "speed.json").read_text()).items()}
    return result


def tool_hard(kit, image):
    with server(kit, image, "fast", volume_args(kit)):
        result = kit.out / "tool-hard.json"
        kit.run(kit.args.tool_eval, "--base-url", f"http://127.0.0.1:{kit.args.port}/v1", "--api-key", "local-only",
                "--model", "local-ai", "--hardmode-only", "--seed", "42", "--no-think", "--temperature", "0",
                "--parallel", "1", "--trials", "1", "--no-live", "--output-dir", kit.out / "tool-runs",
                "--json-file", result, output=kit.out / "tool-hard.log", timeout=5400, allow=(0, 2))
    report = json.loads(result.read_text())
    if report["status"] != "completed" or not report["total_scenarios"]:
        raise ValueError("incomplete tool-eval hard-mode report")
    return {"score": report["final_score"], "scenarios": report["total_scenarios"],
            "warnings": len(report["safety_warnings"]), "artifacts": [result.name]}


def probe(kit, image, issue):
    rows = []
    env = {"HIBANA_THINK_BUDGET_FRAC": "0.10", "HIBANA_THINK_BUDGET_GRACE": "0"} if issue == 47 else {}
    profiles = (("fast", "0"),) if issue == 47 else (("exact", "0"), ("exact", "1"))
    for profile, opt_in in profiles:
        kit.args.profile = profile
        with server(kit, image, f"{profile}-eos{opt_in}", volume_args(kit),
                    extra_env={**env, "HIBANA_VISIBLE_EOS_GUARD": opt_in}) as container:
            cases = SHORT_ANSWERS if issue == 47 else ((None, INLINE_FENCE),)
            for expected, prompt in cases:
                started = datetime.now(timezone.utc).isoformat()
                message, stats = retest.chat(kit, [{"role": "user", "content": prompt}], 256 if issue == 47 else 2048,
                                             temperature=0, seed=42,
                                             chat_template_kwargs={"enable_thinking": True})
                log = kit.run("docker", "logs", "--since", started, container, timeout=15)
                visible = (message.get("content") or "").strip()
                forced = any(f"type={event} " in log for event in ("budget", "think_rep", "premature_eos"))
                rescued = "type=post_close_eos " in log
                if issue == 47:
                    status = ("pass" if visible == expected and stats["finish_reason"] == "stop" and not rescued
                              else "fail") if forced else "inconclusive"
                else:
                    status = "pass" if stats["finish_reason"] == "stop" and visible.count("```") == 2 else "fail"
                rows.append({"profile": profile, "eos_guard": opt_in, "prompt": prompt, "expected": expected,
                             "message": message, **stats, "forced_close": forced, "post_close_rescue": rescued,
                             "status": status, "guard_log": [line for line in log.splitlines() if "think_guard:" in line]})
                kit.saved("results.json", rows)
    return {"cases": {state: sum(row["status"] == state for row in rows)
                      for state in ("pass", "fail", "inconclusive")}, "artifacts": ["results.json"]}


def lcb(kit, image, label, extra_env):
    items = read_items(kit.args.lcb_items)
    rows = []
    with server(kit, image, "fast", volume_args(kit), extra_env={"PARALLEL": "1", **extra_env}) as container:
        config = kit.http_json("/get_server_info").get("config", {})
        for setting, value in extra_env.items():
            key = setting.removeprefix("HIBANA_").lower()
            expected = int(value) if value.isdecimal() else value
            if config.get(key) != expected:
                raise ValueError(f"{label}: expected applied {key}={expected}, got {config.get(key)}")
        for index, (qid, prompt) in enumerate(items):
            started = datetime.now(timezone.utc).isoformat()
            message, stats = retest.chat(kit, [{"role": "user", "content": prompt}], kit.args.lcb_max_tokens,
                                         temperature=1.0, top_p=0.95, seed=42 + index, reasoning_effort="xhigh",
                                         chat_template_kwargs={"enable_thinking": True})
            content = message.get("content") or ""
            blocks = re.findall(r"(?ms)^[ \t]*```(?:python)?[ \t]*\n(.*?)^[ \t]*```[ \t]*$", content)
            code = blocks[-1].strip() if blocks else ""
            log = kit.run("docker", "logs", "--since", started, container, timeout=10)
            timings = [json.loads(line).get("decode_tok_s") for line in log.splitlines()
                       if line.startswith("{") and '"/v1/chat/completions"' in line]
            rows.append({"question_id": qid, "code": code, "message": message, **stats,
                         "decode_tok_s": timings[-1] if timings else None})
            kit.saved("generations.json", rows)
    grader = Path(__file__).with_name("lcb_grade.py")
    output = kit.run("docker", "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
                     "--tmpfs", "/tmp:rw,nosuid,nodev,size=1g", "--memory", "8g", "--cpus", "8",
                     "--pids-limit", "512", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                     "--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp", "-e", "PYTHONPATH=/lcb",
                     *mount(kit.args.lcb_repo, "/lcb", True), *mount(kit.args.lcb_data_dir, "/data", True),
                     *mount(kit.out / "generations.json", "/run/generations.json", True),
                     *mount(grader, "/lcb_grade.py", True), kit.args.lcb_grader_image,
                     "python", "/lcb_grade.py", timeout=5400)
    try:
        grades = json.loads(output.splitlines()[-1])
    except (ValueError, IndexError) as error:
        raise ValueError(f"LiveCodeBench grader produced no verdicts: {output[-2000:]}") from error
    if set(grades) != {qid for qid, _ in items} or any(type(value) is not bool for value in grades.values()):
        raise ValueError("LiveCodeBench grader did not return 40 boolean verdicts")
    kit.saved("grades.json", grades)
    output_tokens = sum(row["usage"]["completion_tokens"] for row in rows)
    measured = [row["decode_tok_s"] for row in rows if row["decode_tok_s"] is not None]
    return {"passed": sum(grades.values()), "total": len(grades), "accuracy": sum(grades.values()) / len(grades),
            "completion_tokens": output_tokens, "prompt_tokens": sum(row["usage"]["prompt_tokens"] for row in rows),
            "decode_tok_s_median": statistics.median(measured) if measured else None,
            "decode_samples": len(measured),
            "end_to_end_tok_s": output_tokens / max(0.01, sum(row["duration_seconds"] for row in rows)),
            "length_caps": sum(row["finish_reason"] == "length" for row in rows), "engine_config": config,
            "artifacts": ["generations.json", "grades.json"]}
