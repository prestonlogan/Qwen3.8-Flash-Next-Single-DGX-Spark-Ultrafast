"""Score only the selected LiveCodeBench rows using the upstream evaluator in the isolated grader."""
import base64
import contextlib
import json
from pathlib import Path
import pickle
import sys
import zlib

from lcb_runner.evaluation.compute_code_generation_metrics import evaluate_generations


def records(path):
    with path.open() as source:
        return [json.loads(line) for line in source if line.strip()]


def sample(problem):
    public = json.loads(problem["public_test_cases"])
    private = problem["private_test_cases"]
    try:
        private = json.loads(private)
    except json.JSONDecodeError:
        # LiveCodeBench's release files encode some fixtures as compressed pickles.
        private = json.loads(pickle.loads(zlib.decompress(base64.b64decode(private))))
    tests = public + private
    return {"input_output": json.dumps({"inputs": [t["input"] for t in tests],
                                        "outputs": [t["output"] for t in tests],
                                        "fn_name": json.loads(problem["metadata"]).get("func_name")})}


def main():
    rows = json.loads(Path("/run/generations.json").read_text())
    wanted = {row["question_id"] for row in rows}
    problems = {}
    for shard in sorted(Path("/data").glob("test*.jsonl")):
        for problem in records(shard):
            qid = str(problem["question_id"])
            if qid in wanted:
                if qid in problems and problem != problems[qid]:
                    raise ValueError(f"conflicting LiveCodeBench fixtures for {qid}")
                problems[qid] = problem
    missing = sorted(wanted - problems.keys())
    if missing:
        raise ValueError(f"missing LiveCodeBench fixtures: {missing}")
    samples = [sample(problems[row["question_id"]]) for row in rows]
    with contextlib.redirect_stdout(sys.stderr):
        verdicts, _ = evaluate_generations(samples, [[row["code"]] for row in rows],
                                          num_process_evaluate=8, timeout=6)
    print(json.dumps({row["question_id"]: bool(verdicts[i][0]) and all(x == 1 for x in verdicts[i][0])
                      for i, row in enumerate(rows)}))


if __name__ == "__main__":
    main()
