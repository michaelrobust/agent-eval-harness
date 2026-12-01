"""Harness core: prompt + dataset registries, run execution, SQLite trace store."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
import statistics
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import yaml

from .providers import PRICE_TABLE_VERSION, make_provider
from .tasks import supply_ranking

ROOT = Path(__file__).resolve().parent.parent
TASKS = {supply_ranking.NAME: supply_ranking}
DB = ROOT / "traces.db"


# ----------------------------------------------------------------------- registry
@dataclass
class PromptVersion:
    task: str
    version: str
    status: str  # draft | candidate | champion | retired
    parent: str | None
    change_reason: str
    system: str
    user_template: str
    native_schema: bool

    @classmethod
    def load(cls, task: str, version: str) -> "PromptVersion":
        d = yaml.safe_load((ROOT / "prompts" / task / f"{version}.yaml").read_text())
        return cls(task=task, **d)

    @property
    def sha(self) -> str:
        return hashlib.sha256((self.system + self.user_template + str(self.native_schema)).encode()).hexdigest()[:12]


def dataset_path(task: str, name: str) -> Path:
    return ROOT / "datasets" / task / f"{name}.jsonl"


def load_dataset(task: str, name: str) -> tuple[list[dict], str]:
    p = dataset_path(task, name)
    raw = p.read_bytes()
    return [json.loads(l) for l in raw.decode().splitlines() if l.strip()], hashlib.sha256(raw).hexdigest()[:16]


# --------------------------------------------------------------------- trace store
SCHEMA = """
create table if not exists runs (
  run_id text primary key, created_at text, task text, prompt_version text, prompt_sha text,
  model text, dataset text, dataset_sha text, git_commit text, price_table text, mode text, metrics text);
create table if not exists results (
  run_id text, case_id text, tags text, output text, schema_ok int, contract_ok int, task_ok int,
  violations text, latency_ms real, input_tokens int, output_tokens int, cost_usd real,
  primary key (run_id, case_id));
"""


def db() -> sqlite3.Connection:
    con = sqlite3.connect(DB)
    con.executescript(SCHEMA)
    return con


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    if not xs:
        return 0.0
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def metrics(rows: list[dict]) -> dict:
    n = len(rows)
    lat = [r["latency_ms"] / 1000 for r in rows]
    return {
        "n": n,
        "schema_compliance": round(sum(r["schema_ok"] for r in rows) / n, 4),
        "contract_compliance": round(sum(r["contract_ok"] for r in rows) / n, 4),
        "task_accuracy": round(sum(r["task_ok"] for r in rows) / n, 4),
        "latency_p50_s": round(pct(lat, 0.5), 3),
        "latency_p95_s": round(pct(lat, 0.95), 3),
        "cost_per_run_usd": round(statistics.mean(r["cost_usd"] for r in rows), 6),
        "cost_total_usd": round(sum(r["cost_usd"] for r in rows), 4),
        "output_tokens_mean": round(statistics.mean(r["output_tokens"] for r in rows), 1),
    }


# --------------------------------------------------------------------------- runs
def run_suite(task: str, prompt_version: str, model: str, dataset: str, mode: str = "replay", workers: int = 6) -> tuple[str, dict]:
    mod = TASKS[task]
    pv = PromptVersion.load(task, prompt_version)
    cases, ds_sha = load_dataset(task, dataset)
    provider = make_provider(model, mode)
    schema = mod.json_schema() if pv.native_schema else None
    if model.startswith("mlx:"):
        workers = 1  # one GPU, serialized

    def one(case):
        user = pv.user_template.format(context=mod.render_context(case["context"]))
        c = provider.complete(pv.system, user, schema)
        schema_ok, contract_ok, viol = mod.evaluate(case, c.text)
        return {"case_id": case["case_id"], "tags": case.get("tags", []), "output": c.text, "schema_ok": schema_ok,
                "contract_ok": contract_ok, "task_ok": contract_ok and not viol, "violations": viol,
                "latency_ms": c.latency_ms, "input_tokens": c.input_tokens, "output_tokens": c.output_tokens, "cost_usd": c.cost_usd}

    with ThreadPoolExecutor(max_workers=workers) as ex:
        rows = list(ex.map(one, cases))
    m = metrics(rows)
    run_id = f"{task}-{prompt_version}-{model.split('/')[-1]}-{dataset}-{uuid.uuid4().hex[:6]}"
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    con = db()
    con.execute("insert into runs values (?,?,?,?,?,?,?,?,?,?,?,?)", (
        run_id, dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), task, prompt_version, pv.sha,
        model, dataset, ds_sha, commit, PRICE_TABLE_VERSION, mode, json.dumps(m)))
    con.executemany("insert into results values (?,?,?,?,?,?,?,?,?,?,?,?)", [
        (run_id, r["case_id"], json.dumps(r["tags"]), r["output"], r["schema_ok"], r["contract_ok"], r["task_ok"],
         json.dumps(r["violations"]), r["latency_ms"], r["input_tokens"], r["output_tokens"], r["cost_usd"]) for r in rows])
    con.commit()
    return run_id, m


def load_run(run_id: str) -> tuple[dict, list[dict]]:
    con = db()
    con.row_factory = sqlite3.Row
    run = dict(con.execute("select * from runs where run_id=?", (run_id,)).fetchone())
    run["metrics"] = json.loads(run["metrics"])
    rows = [dict(r) for r in con.execute("select * from results where run_id=? order by case_id", (run_id,))]
    for r in rows:
        r["violations"] = json.loads(r["violations"])
        r["tags"] = json.loads(r["tags"])
    return run, rows


def latest_run(task: str, prompt_version: str, model: str, dataset: str) -> str | None:
    row = db().execute("select run_id from runs where task=? and prompt_version=? and model=? and dataset=? order by created_at desc, rowid desc limit 1",
                       (task, prompt_version, model, dataset)).fetchone()
    return row[0] if row else None
