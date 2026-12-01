"""Failure clustering, review queue, failure-mode registry and the promotion gate."""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

import yaml

from .core import ROOT, load_run

REGISTRY = ROOT / "failure_registry.yaml"
GATE = ROOT / "gate.yaml"


def _signature(v: dict) -> str:
    field = re.sub(r"OPT-\d+", "OPT-*", v["field"])
    field = re.sub(r"\.\d+\.", ".*.", field)
    return f"{v['code']} @ {field}"


def cluster(run_id: str) -> list[dict]:
    """Group per-case violations into clusters a reviewer reads once instead of case by case."""
    _, rows = load_run(run_id)
    groups: dict[str, list[str]] = defaultdict(list)
    for r in rows:
        for sig in sorted({_signature(v) for v in r["violations"]}):
            groups[sig].append(r["case_id"])
    failed = sum(1 for r in rows if not r["task_ok"])
    out = [{"signature": k, "cases": len(v), "share_of_failed_cases": round(len(v) / failed, 3) if failed else 0, "examples": v[:5]}
           for k, v in groups.items()]
    return sorted(out, key=lambda c: -c["cases"])


def review_markdown(run_id: str) -> str:
    run, rows = load_run(run_id)
    m = run["metrics"]
    failed = [r for r in rows if not r["task_ok"]]
    cl = cluster(run_id)
    lines = [f"# Review queue - {run_id}", "",
             f"prompt {run['prompt_version']} ({run['prompt_sha']}) | model {run['model']} | dataset {run['dataset']} ({run['dataset_sha']})", "",
             f"schema {m['schema_compliance']:.1%} | contract {m['contract_compliance']:.1%} | task {m['task_accuracy']:.1%} | "
             f"p95 {m['latency_p95_s']}s | ${m['cost_per_run_usd']}/run", "",
             f"**{len(failed)} failed cases collapse into {len(cl)} clusters.**", "",
             "| cluster | cases | share of failed | examples |", "|---|---|---|---|"]
    lines += [f"| `{c['signature']}` | {c['cases']} | {c['share_of_failed_cases']:.0%} | {', '.join(c['examples'])} |" for c in cl]
    if failed:
        ex = failed[0]
        lines += ["", f"## Example: {ex['case_id']}", "```", ex["output"][:1500], "```", f"violations: {ex['violations']}"]
    return "\n".join(lines) + "\n"


def _semver(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


def load_registry() -> list[dict]:
    return yaml.safe_load(REGISTRY.read_text()) or [] if REGISTRY.exists() else []


def gate(candidate_run: str, champion_run: str | None) -> tuple[bool, list[str]]:
    """Promotion gate. Returns (passed, reasons). Used as a CI step (non-zero exit on failure)."""
    cfg = yaml.safe_load(GATE.read_text())
    cand, cand_rows = load_run(candidate_run)
    cm = cand["metrics"]
    reasons: list[str] = []
    for metric, floor in cfg["absolute_floors"].items():
        if cm[metric] < floor:
            reasons.append(f"{metric} {cm[metric]:.3f} < floor {floor}")
    if champion_run:
        champ, _ = load_run(champion_run)
        for metric in cfg["no_regression"]:
            drop = champ["metrics"][metric] - cm[metric]
            if drop > cfg["max_regression"]:
                reasons.append(f"{metric} regressed {drop:.3f} vs champion {champion_run}")
        lim = cfg.get("max_cost_increase")
        if lim is not None and champ["metrics"]["cost_per_run_usd"] > 0:
            inc = cm["cost_per_run_usd"] / champ["metrics"]["cost_per_run_usd"] - 1
            if inc > lim:
                reasons.append(f"cost per run +{inc:.0%} > allowed +{lim:.0%}")
    # registry: every known failure mode has regression cases that must stay fixed
    by_case = {r["case_id"]: r for r in cand_rows}
    cand_ver = _semver(cand["prompt_version"])
    for entry in load_registry():
        # only model failure modes already fixed at or before this prompt version are enforced
        if entry.get("status") != "fixed" or entry.get("kind") != "model" or cand_ver < _semver(entry["fixed_in"]):
            continue
        for cid in entry.get("regression_cases", []):
            r = by_case.get(cid)
            if r is None:
                continue
            codes = {v["code"] for v in r["violations"]}
            if entry["code"] in codes:
                reasons.append(f"re-introduced {entry['id']} ({entry['code']}) on {cid}")
    return not reasons, reasons
