"""Build, test, and restore the pre-run Spark service under one GPU lock."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time
import urllib.request

import retest
import spark_workloads as work
from spark_runner import Kit, MemoryFloor, ServerCleanupError, handle_termination
from tc87_bisect import make_context


IMAGE = "hibana-flashnext-vision:v15-guard-followups-v4"
BASELINE = "cb6380455a368ba9d68faea9a3582fa046fa5f5d"
BASE_IMAGE = "hibana-flashnext-vision:v15-lcb-v140"
EXPECTED = "estimates per step below, with about 12–42 hours total for cached weights"
STEPS = (
    ("build", "Build the final image with patches 0001–0038", "5–90 min"),
    ("quality", "Run the greedy repeatability, loop and c8 quality suite", "25–60 min"),
    ("tool-hard", "Run tool-eval-bench hard mode only", "4–15 min"),
    ("speed", "Run the recipe’s text, image and four-client speed bench", "3–15 min"),
    ("issue40-moe1024", "#40 at 1024 rows, with tool-eval and uncached 561-token TTFT", "15–50 min"),
    ("issue40-moe256", "#40 at 256 rows, with tool-eval and uncached 561-token TTFT", "15–50 min"),
    ("issue24", "#24 long lists and essays, five runs per workload on fast and exact", "45–120 min"),
    ("issue33", "#33 six agent tasks at low, medium and xhigh, three repeats", "90–225 min"),
    ("issue45", "#45 inline-fence prompt on exact, EOS guard off and on", "4–15 min"),
    ("issue47", "#47 short answers C and #### 350 after a forced close", "2–10 min"),
    ("lcb-inputs", "Verify the frozen 40-item LiveCodeBench v6 manifest, fixtures and CPU grader", "1–5 min"),
    ("build-v140", "Build the v1.4.0 control from its pinned recipe and launcher", "5–90 min"),
    ("lcb-v140", "LiveCodeBench v6 thinking 40, v1.4.0 fast", "2–8 h"),
    ("lcb-final", "LiveCodeBench v6 thinking 40, final fast defaults", "2–8 h"),
    ("lcb-fp32", "LiveCodeBench v6 thinking 40, final fast with HIBANA_SSM_STATE=fp32", "2–8 h"),
    ("lcb-fp32-all-experts", "LiveCodeBench v6 thinking 40, final fp32 with HIBANA_MOE_KEEP=10 and HIBANA_MOE_BUDGET=0", "2–8 h"),
)
RETESTS = {
    "issue40-moe1024": ("40", "--moe-pair-rows", "1024", "--ttft-561"),
    "issue40-moe256": ("40", "--moe-pair-rows", "256", "--ttft-561"),
    "issue24": ("24",),
    "issue33": ("33", "--repeats", "3"),
}
LCB_ARMS = {
    "lcb-v140": {},
    "lcb-final": {},
    "lcb-fp32": {"HIBANA_SSM_STATE": "fp32"},
    "lcb-fp32-all-experts": {"HIBANA_SSM_STATE": "fp32", "HIBANA_MOE_KEEP": "10", "HIBANA_MOE_BUDGET": "0"},
}
INSPECT = ('{"id":{{json .Id}},"image":{{json .Config.Image}},"image_id":{{json .Image}},'
           '"running":{{json .State.Running}},"auto_remove":{{json .HostConfig.AutoRemove}},'
           '"compose_project":{{json (index .Config.Labels "com.docker.compose.project")}},'
           '"compose_files":{{json (index .Config.Labels "com.docker.compose.project.config_files")}}}')
GATEWAY = "http://127.0.0.1:30002"
STANDALONE = "http://127.0.0.1:8888"


def inspect_container(run, name):
    try:
        return json.loads(run("docker", "inspect", "--type", "container", "--format", INSPECT, name, timeout=15))
    except subprocess.CalledProcessError as error:
        if "No such" in (error.output or ""):
            return None
        raise


def recovery_run(*args, timeout=120, check=True):
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, timeout=timeout, check=False)
    result.stdout = result.stdout.strip()
    if check:
        result.check_returncode()
    return result.stdout


def snapshot(kit):
    args = kit.args
    original = inspect_container(kit.run, args.serving_container)
    if original is None or not original["running"]:
        raise RuntimeError(f"{args.serving_container} is not running; no serving baseline to restore")
    gateway = bool(args.gateway_unit and
                   kit.run("systemctl", "--user", "is-active", args.gateway_unit, timeout=15, check=False) == "active")
    if original["auto_remove"] and not gateway:
        raise RuntimeError("the standalone serving container is configured to remove itself when stopped")
    return {**original, "name": args.serving_container, "gateway_unit": args.gateway_unit if gateway else "",
            "url": args.restore_url or (GATEWAY if gateway else STANDALONE), "model": args.restore_model}


def pause(kit, original):
    if original["gateway_unit"]:
        kit.run("systemctl", "--user", "stop", original["gateway_unit"], timeout=120)
    current = inspect_container(kit.run, original["name"])
    if current and current["running"]:
        if current["id"] != original["id"]:
            raise RuntimeError("serving container changed after the snapshot")
        kit.run("docker", "stop", "--time", "60", original["id"], timeout=75)
    current = inspect_container(kit.run, original["name"])
    if current and current["running"]:
        raise RuntimeError("serving container is still running")


def smoke(original, timeout):
    endpoint = original["url"].rstrip("/") + "/v1/chat/completions"
    payload = {"model": original["model"], "temperature": 0, "max_tokens": 12,
               "chat_template_kwargs": {"enable_thinking": False},
               "messages": [{"role": "user", "content": "Reply with OK."}]}
    request = urllib.request.Request(endpoint, json.dumps(payload).encode(),
                                     {"Content-Type": "application/json"})
    deadline = time.monotonic() + timeout
    last_error = "no reply"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(request, timeout=min(120, max(1, deadline - time.monotonic()))) as response:
                data = json.load(response)
                if (data["choices"][0]["message"].get("content") or "").strip():
                    return {"http": response.status, "text_returned": True}
                last_error = "empty completion"
        except (OSError, ValueError, KeyError, IndexError) as error:
            last_error = str(error)
        time.sleep(3)
    raise RuntimeError(f"the original serving endpoint did not answer: {last_error}")


def stop_remaining_test_servers(kit):
    for path in sorted((kit.out / "steps").rglob("config.json")):
        container = json.loads(path.read_text()).get("container")
        if not container:
            continue
        if not container.startswith("v15-retest-"):
            raise RuntimeError(f"unexpected test container in {path}")
        state = inspect_container(recovery_run, container)
        if state and state["running"]:
            kit.note(f"Stop remaining test container {container}")
            recovery_run("docker", "kill", state["id"], timeout=20)
            state = inspect_container(recovery_run, container)
            if state and state["running"]:
                raise RuntimeError(f"{container} is still running after cleanup")


def restore(kit, original):
    stop_remaining_test_servers(kit)
    if original["gateway_unit"]:
        kit.note(f"Restore {original['gateway_unit']} and reload {original['model']}")
        recovery_run("systemctl", "--user", "start", original["gateway_unit"])
    else:
        kit.note(f"Restart the original container {original['id']}")
        recovery_run("docker", "start", original["id"])
    response = smoke(original, kit.args.start_timeout)
    current = inspect_container(recovery_run, original["name"])
    fields = ("image_id", "image", "compose_project", "compose_files")
    if not current or not current["running"] or any(current[k] != original[k] for k in fields):
        raise RuntimeError("the responding server does not match the original image and Compose stack")
    if not original["gateway_unit"] and current["id"] != original["id"]:
        raise RuntimeError("the original standalone container was not restored")
    return {**response, "image": current["image"], "image_id": current["image_id"], "id": current["id"]}


def plan(args):
    print("Acquire flock /tmp/spark-gpu.lock for the full live run.")
    print("Record and pause the original serving stack. Keep images and caches.")
    for name, label, estimate in STEPS:
        print(f"{name:<24} {label} ({estimate})")
    print("Abort on two consecutive MemAvailable checks below 12 GiB.")
    print("Resume with --resume and the same --out. Keep partial attempts and skip completed steps.")
    print("Restore and smoke-test the original serving stack.")
    print(f"Write summary.md, step receipts, and raw results under {args.out}.")


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def prepare_lcb(kit):
    args = kit.args
    if not (args.lcb_items and args.lcb_repo and args.lcb_data_dir):
        raise ValueError("supply --lcb-items, --lcb-repo and --lcb-data-dir for the frozen LiveCodeBench run")
    work.read_items(args.lcb_items)
    revision = kit.run("git", "-C", args.lcb_repo, "rev-parse", "HEAD")
    if revision != work.GRADE_REV or kit.run("git", "-C", args.lcb_repo, "status", "--porcelain", "--untracked-files=no"):
        raise ValueError(f"use a clean LiveCodeBench checkout at {work.GRADE_REV}")
    shards = sorted(args.lcb_data_dir.glob("test*.jsonl"))
    if not any(p.name == "test6.jsonl" for p in shards):
        raise ValueError("LiveCodeBench v6 fixtures require test6.jsonl and any earlier selected shards")
    return {"manifest_sha256": digest(args.lcb_items),
            "fixture_sha256": {path.name: digest(path) for path in shards},
            "grader_image_id": kit.run("docker", "image", "inspect", "--format", "{{.Id}}", args.lcb_grader_image),
            "grader_revision": revision, "max_tokens": args.lcb_max_tokens}


def build(kit, historical=False):
    if historical:
        context = kit.out / "context"
        make_context(retest.RECIPE, BASELINE, context)
        tag = BASE_IMAGE
    else:
        context = retest.RECIPE
        numbers = [int(n) for n in re.findall(r"git apply /opt/patches/(\d{4})-", (context / "Dockerfile").read_text())]
        if numbers != list(range(1, 39)):
            raise ValueError("final Dockerfile must apply patches 0001–0038 in order")
        tag = IMAGE
    kit.run("docker", "build", "-t", tag, context, output=kit.out / "build.log", timeout=10800)
    return {"image_id": kit.run("docker", "image", "inspect", "--format", "{{.Id}}", tag),
            "context": str(context), "image_tag": tag, "artifacts": ["build.log"]}


def issue_retest(kit, image, options):
    issue, *extra = options
    output = kit.out / "retest"
    args = kit.args
    code = retest.main([issue, "--out", str(output), "--image", image, "--port", str(args.port),
                        "--hf-cache", str(args.hf_cache), "--data-dir", str(args.data_dir),
                        "--start-timeout", str(args.start_timeout), "--tool-eval", args.tool_eval, *extra])
    result = json.loads((output / "summary.json").read_text())
    if code:
        error = result.get("error", "retest did not complete")
        if result.get("stop_run"):
            raise ServerCleanupError(error)
        raise RuntimeError(error)
    files = ["retest/summary.json", "retest/results.json"]
    details = {"records": result["records"], "artifacts": files,
               "minimum_available_kib": result.get("minimum_available_kib")}
    if issue == "40":
        details["scores"] = [row["score"] for row in json.loads((output / "results.json").read_text())
                             if row["case"].startswith("full-")]
        details["ttft_ms"] = json.loads((output / "ttft-561.json").read_text())["ttft_ms"]
        files.append("retest/ttft-561.json")
    return details


def execute(kit, name, completed):
    if name in ("build", "build-v140"):
        return build(kit, historical=name == "build-v140")
    if name == "lcb-inputs":
        return prepare_lcb(kit)
    image = completed["build"]["image_id"]
    if name in LCB_ARMS:
        if name == "lcb-v140":
            control = completed["build-v140"]
            image = control["image_id"]
            kit.args.recipe = Path(control["context"])
        kit.args.lcb_grader_image = completed["lcb-inputs"]["grader_image_id"]
        return work.lcb(kit, image, name, LCB_ARMS[name])
    if name in RETESTS:
        return issue_retest(kit, image, RETESTS[name])
    if name == "issue45" or name == "issue47":
        return work.probe(kit, image, int(name[-2:]))
    return {"quality": work.quality, "tool-hard": work.tool_hard, "speed": work.speed}[name](kit, image)


def dependencies(name):
    if name in ("build", "lcb-inputs"):
        return ()
    if name == "build-v140":
        return ("lcb-inputs",)
    if name == "lcb-v140":
        return ("build-v140", "lcb-inputs")
    if name in LCB_ARMS:
        return ("build", "lcb-inputs")
    return ("build",)


def completed_steps(kit):
    found = {}
    for name, _, _ in STEPS:
        path = kit.out / "steps" / name / "complete.json"
        if not path.is_file():
            continue
        row = json.loads(path.read_text())
        folder = kit.out / row["attempt"]
        if not folder.is_dir() or any(not (folder / file).is_file() for file in row.get("artifacts", ())):
            raise ValueError(f"{name} has a completed receipt with missing artifacts")
        if "image_id" in row:
            kit.run("docker", "image", "inspect", "--format", "{{.Id}}", row["image_id"])
        if name == "lcb-inputs":
            current = prepare_lcb(kit)
            if any(row.get(key) != value for key, value in current.items()):
                raise ValueError("LiveCodeBench inputs changed since the completed step")
        found[name] = row
    return found


def save_summary(kit, receipt):
    kit.saved("summary.json", receipt)
    lines = ["# v1.5 Spark test run", "", f"Status **{receipt['status']}**.",
             f"Candidate `{IMAGE}`.", f"Elapsed {receipt['elapsed_seconds'] / 60:.1f} minutes.", ""]
    if receipt.get("error"):
        lines += [f"Run error: {receipt['error']}", ""]
    if receipt.get("restore"):
        row = receipt["restore"]
        details = "verified a chat response" if row.get("text_returned") else row.get("error", "not needed")
        lines += [f"Restoration: {details}.", ""]
    for row in receipt["runs"]:
        path = row.get("attempt")
        name = f"[{row['name']}]({path}/result.json)" if path else row["name"]
        line = f"- {name} · {row['status']}"
        if row.get("error"):
            line += f" · {row['error']}"
        if "score" in row:
            line += f" · score {row['score']} · {row['warnings']} warnings"
        if "matched_greedy_cases" in row:
            line += f" · repeatable greedy cases {row['matched_greedy_cases']}/{row['greedy_cases']}"
        if "ttft_ms" in row:
            line += f" · TTFT {row['ttft_ms']:.1f} ms · scores {row['scores']}"
        if "cases" in row:
            line += " · " + ", ".join(f"{count} {state}" for state, count in row["cases"].items())
        lines.append(line)
    arms = [row for row in receipt["runs"] if row["name"] in LCB_ARMS and "accuracy" in row]
    if arms:
        lines += ["", "## LiveCodeBench v6 thinking", "",
                  "| Arm | Correct | Prompt tokens | Output tokens | Median decode tok/s | End-to-end tok/s | Cap hits |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for row in arms:
            decode = "unavailable" if row["decode_tok_s_median"] is None else (
                f"{row['decode_tok_s_median']:.1f} ({row['decode_samples']}/{row['total']})")
            lines.append(f"| {row['name']} | {row['passed']}/{row['total']} ({row['accuracy']:.1%}) | "
                         f"{row['prompt_tokens']:,} | {row['completion_tokens']:,} | {decode} | "
                         f"{row['end_to_end_tok_s']:.1f} | {row['length_caps']} |")
        by_name = {row["name"]: row for row in arms}
        if "lcb-final" in by_name and "lcb-fp32" in by_name:
            delta = by_name["lcb-fp32"]["accuracy"] - by_name["lcb-final"]["accuracy"]
            lines += ["", f"FP32 minus final defaults on the same 40 prompts: {delta * 100:+.1f} percentage points."]
    (kit.out / "summary.md").write_text("\n".join(lines) + "\n")


def run(kit):
    args = kit.args
    original = None
    pending = kit.out / "restore-pending.json"
    summary = {"status": "completed", "runs": []}
    try:
        if pending.is_file():
            kit.note("Recover the recorded serving stack from the interrupted run")
            kit.saved("restoration.json", restore(kit, json.loads(pending.read_text())))
            pending.unlink()

        identity = {"commit": kit.run("git", "-C", retest.RECIPE, "rev-parse", "HEAD"),
                    "hf_cache": str(args.hf_cache), "data_dir": str(args.data_dir), "tool_eval": args.tool_eval}
        if kit.run("git", "-C", retest.RECIPE, "status", "--porcelain", "--untracked-files=no"):
            raise ValueError("commit the recipe changes before building this validation run")
        plan_file = kit.out / "plan.json"
        if plan_file.is_file() and json.loads(plan_file.read_text()) != identity:
            raise ValueError("recipe inputs changed. Use a fresh output directory")
        kit.saved("plan.json", identity)
        summary.update(identity)
        completed = completed_steps(kit)
        if len(completed) == len(STEPS):
            summary["runs"] = [{**completed[name], "status": "resumed"} for name, _, _ in STEPS]
            return 0

        original = snapshot(kit)
        kit.saved("serving-before.json", original)
        kit.saved(pending.name, original)
        pause(kit, original)
        for name, label, estimate in STEPS:
            if name in completed:
                summary["runs"].append({**completed[name], "status": "resumed"})
                continue
            missing = [key for key in dependencies(name) if key not in completed]
            if missing:
                summary["runs"].append({"name": name, "status": "blocked", "error": "requires " + ", ".join(missing)})
                summary["status"] = "partial"
                continue
            folder = kit.out / "steps" / name
            attempt = folder / f"attempt-{1 + len(list(folder.glob('attempt-*'))):03}"
            sub = Kit(argparse.Namespace(**{**vars(args), "out": attempt, "recipe": retest.RECIPE,
                                            "profile": "fast", "tuning": "v1.1"}))
            sub.note(label)
            row = {"name": name, "attempt": str(attempt.relative_to(kit.out))}
            fatal = None
            try:
                row.update(execute(sub, name, completed), status="completed")
            except (Exception, KeyboardInterrupt) as error:
                row.update(status="failed", error=str(error) or "interrupted")
                summary["status"] = "partial"
                if isinstance(error, (MemoryFloor, ServerCleanupError, KeyboardInterrupt)):
                    fatal = error
            row.update(elapsed_seconds=sub.timing(estimate)["elapsed_seconds"], expected_runtime=estimate)
            if sub.low_kib is not None:
                low = row.get("minimum_available_kib")
                row["minimum_available_kib"] = sub.low_kib if low is None else min(low, sub.low_kib)
            summary["runs"].append(row)
            sub.saved("result.json", row)
            if row["status"] == "completed":
                kit.saved(f"steps/{name}/complete.json", row)
                completed[name] = row
            save_summary(kit, {**summary, **kit.timing(EXPECTED)})
            if fatal:
                raise fatal
            kit.check_memory()
    except (Exception, KeyboardInterrupt) as error:
        summary.update(status="aborted", error=str(error) or "test run interrupted")
        kit.note(summary["error"])
    finally:
        if original is not None and pending.is_file():
            try:
                summary["restore"] = restore(kit, original)
                pending.unlink()
            except (Exception, KeyboardInterrupt) as error:
                summary["restore"] = {"error": str(error) or "restoration interrupted"}
                summary["status"] = "restore-failed"
                kit.note(summary["restore"]["error"])
            kit.saved("restoration.json", summary["restore"])
        save_summary(kit, {**summary, **kit.timing(EXPECTED)})
    return 0 if summary["status"] == "completed" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    parser.add_argument("--out", type=Path, default=Path("results") / f"v15-guard-followups-{stamp}")
    parser.add_argument("--hf-cache", type=Path, default=Path.home() / ".cache/huggingface")
    parser.add_argument("--data-dir", type=Path, default=Path.home() / ".cache/hibana-flashnext")
    parser.add_argument("--port", type=int, default=18889)
    parser.add_argument("--start-timeout", type=int, default=1800)
    parser.add_argument("--tool-eval", default="tool-eval-bench")
    parser.add_argument("--serving-container", default="hibana-flashnext")
    parser.add_argument("--gateway-unit", default="llama-swap.service")
    parser.add_argument("--restore-url", help="OpenAI base URL without /v1 for the pre-run service")
    parser.add_argument("--restore-model", default="qwen3.8-flash-next-hibana-fast")
    parser.add_argument("--lcb-items", type=Path, help="Frozen lcb_v6_gate2_40 JSONL of question_id and verbatim prompt")
    parser.add_argument("--lcb-data-dir", type=Path, help="Local LiveCodeBench v6 JSONL fixture shards")
    parser.add_argument("--lcb-repo", type=Path, help=f"Clean LiveCodeBench checkout at {work.GRADE_REV}")
    parser.add_argument("--lcb-grader-image", default="fnab-grader", help="Local Python image with numpy and tqdm")
    parser.add_argument("--lcb-max-tokens", type=int, default=32768)
    parser.add_argument("--resume", action="store_true", help="reuse completed step receipts in --out")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(f"Expected runtime: {EXPECTED}.", flush=True)
    if args.dry_run:
        plan(args)
        return 0
    if not 1 <= args.port <= 65535 or args.start_timeout < 1 or not 1 <= args.lcb_max_tokens < 262144:
        parser.error("invalid port, startup timeout or LiveCodeBench cap")
    args.out = args.out.expanduser().resolve()
    if args.out.exists() and (not args.out.is_dir() or (any(args.out.iterdir()) and not args.resume)):
        parser.error("--out must be new or empty, or resumed with --resume")
    if args.resume and not (args.out / "plan.json").is_file():
        parser.error("--resume needs the existing run directory with plan.json")
    for name in ("hf_cache", "data_dir", "lcb_items", "lcb_data_dir", "lcb_repo"):
        path = getattr(args, name)
        if path is not None:
            setattr(args, name, path.expanduser().resolve())
    args.context = 262144
    handle_termination()
    return run(Kit(args))


if __name__ == "__main__":
    raise SystemExit(main())
