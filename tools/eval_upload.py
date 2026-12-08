"""Upload saved evaluation results to LangSmith (EU) as experiments (F12).

    $env:AWS_PROFILE = "personal"
    uv run python tools/eval_upload.py evidence/44-eval/assistant_v2

Reads the <config>.json files that tools/eval.py wrote and makes one experiment for each, all
on the same dataset, so LangSmith shows the configurations side by side. No model is called:
the saved answers and the saved pass/fail checks are sent as they are, through the same
masked EU client as the app's traces. The data is the made-up evaluation set.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DATASET = "gde-final-assistant-eval"
CHECKS = ("pass", "retrieval_hit", "reciprocal_rank", "facts", "forbidden_absent",
          "not_covered", "rewrite", "citations_valid")


def load_runs(folder: Path) -> dict[str, dict]:
    """config name -> {"<case>.<turn>": row}, for every results file in the folder."""
    runs = {}
    for path in sorted(folder.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not (isinstance(data, dict) and "config" in data and "rows" in data):
            continue   # run-once.json and the like have another shape
        turns, rows = {}, {}
        for row in data["rows"]:
            turns[row["case"]] = turns.get(row["case"], 0) + 1
            rows[f"{row['case']}.{turns[row['case']]}"] = row
        runs[data["config"]] = rows
    return runs


def feedback(row: dict) -> list[dict]:
    """The saved checks as scores; a check that does not apply to a turn (None) is left out."""
    checks = row.get("checks") or {}
    scores = [{"key": k, "score": float(checks[k])} for k in CHECKS if checks.get(k) is not None]
    return scores + [{"key": "cost_usd", "score": row["cost_usd"]}, {"key": "latency_ms", "score": row["ms"]}]


def saved_answers(rows: dict):
    """The "model" of an experiment: it looks the saved answer up. LangSmith allows only
    named parameters such as `inputs` on a target, so the rows are bound here."""
    def target(inputs):
        row = rows.get(inputs["turn"])
        if row is None:
            return {"missing": True}
        return {"answer": row["answer"], "sources": [k["heading"] for k in row["kept"]], "row": row}
    return target


def upload(client, runs: dict[str, dict]) -> list[str]:
    questions = {}
    for rows in runs.values():
        for turn, row in rows.items():
            questions.setdefault(turn, row["question"])
    if not client.has_dataset(dataset_name=DATASET):
        dataset = client.create_dataset(DATASET, description="Repair triage assistant: evaluation turns (made up)")
        client.create_examples(dataset_id=dataset.id,
                               examples=[{"inputs": {"turn": t, "question": q}} for t, q in sorted(questions.items())])

    done = []
    for config, rows in runs.items():
        target = saved_answers(rows)

        def saved_checks(outputs):
            return {"results": [] if outputs.get("missing") else feedback(outputs["row"])}

        client.evaluate(target, data=DATASET, evaluators=[saved_checks], experiment_prefix=config,
                        metadata={"retrieval": config, "source": "saved results of tools/eval.py"},
                        max_concurrency=1)
        done.append(config)
        print(f"uploaded experiment {config}: {len(rows)} turns")
    return done


def main():
    import boto3

    from app import config, tracing

    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    args = ap.parse_args()
    runs = load_runs(args.folder)
    if not runs:
        sys.exit(f"No results files in {args.folder}")
    print(f"Account {boto3.client('sts').get_caller_identity()['Account']}; configurations: {', '.join(runs)}")
    tracing.configure("langsmith", config.LANGSMITH_PROJECT)
    upload(tracing.tracer().client, runs)
    tracing.flush()


if __name__ == "__main__":
    main()
