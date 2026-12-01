"""CLI.

  python -m evalgate dataset                                   # (re)build datasets
  python -m evalgate run --prompt 1.0.0 --model claude-haiku-5-5 [--dataset golden_v1] [--mode record]
  python -m evalgate review <run_id>                           # clustered review queue (markdown)
  python -m evalgate gate --candidate <run_id> [--champion <run_id>]   # exit 1 if blocked
  python -m evalgate runs                                      # list runs
"""

import argparse
import json
import sys

from . import core, review
from .tasks import supply_ranking


def main() -> int:
    ap = argparse.ArgumentParser(prog="evalgate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("dataset")
    r = sub.add_parser("run")
    r.add_argument("--task", default="supply_ranking")
    r.add_argument("--prompt", required=True)
    r.add_argument("--model", default="claude-haiku-5-5")
    r.add_argument("--dataset", default="golden_v1.1")
    r.add_argument("--mode", default="replay", choices=["replay", "record", "cache"])
    r.add_argument("--workers", type=int, default=6)
    rv = sub.add_parser("review")
    rv.add_argument("run_id")
    g = sub.add_parser("gate")
    g.add_argument("--candidate", required=True)
    g.add_argument("--champion")
    sub.add_parser("runs")
    a = ap.parse_args()

    if a.cmd == "dataset":
        cases = supply_ranking.generate(60, seed=5)
        supply_ranking.save_dataset(core.dataset_path("supply_ranking", "golden_v1.1"), cases)
        print(f"golden_v1.1: {len(cases)} cases")
        return 0
    if a.cmd == "run":
        run_id, m = core.run_suite(a.task, a.prompt, a.model, a.dataset, a.mode, a.workers)
        print(run_id)
        print(json.dumps(m, indent=2))
        return 0
    if a.cmd == "review":
        print(review.review_markdown(a.run_id))
        return 0
    if a.cmd == "gate":
        ok, reasons = review.gate(a.candidate, a.champion)
        print("PROMOTE" if ok else "BLOCK")
        for x in reasons:
            print(" -", x)
        return 0 if ok else 1
    if a.cmd == "runs":
        for row in core.db().execute("select run_id, metrics from runs order by created_at, rowid"):
            m = json.loads(row[1])
            print(f"{row[0]:70s} schema {m['schema_compliance']:.3f} contract {m['contract_compliance']:.3f} task {m['task_accuracy']:.3f} p95 {m['latency_p95_s']}s ${m['cost_per_run_usd']}")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
