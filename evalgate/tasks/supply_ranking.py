"""Task pack: rank replenishment options for a supply exception (multi-step reasoning).

The model receives an exception context and a list of supply options, and must:
  1. echo shortage / need-by day, 2. exclude options that arrive after need-by,
  3. size each feasible option (MOQ, max qty, shortage), 4. cost it,
  5. rank by cost per covered unit (tie: earlier arrival), keep the top 3,
  6. recommend rank 1, 7. set the approval flag.
The reference answer is computed deterministically, so every violation is objective.
Scenarios are built on the supply-exception-agent world (Project 1).
"""

from __future__ import annotations

import json
import random
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from supply_agent.solver import candidate_options
from supply_agent.world import HORIZON_DAYS, build_world

NAME = "supply_ranking"
APPROVAL_COST = 5000.0


# ----------------------------------------------------------------- output contract
class RankedOption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rank: int
    option_id: str
    qty: int
    arrives_day: int
    est_cost: float
    cost_per_unit: float


class RankingOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shortage_units: int
    need_by_day: int
    excluded_option_ids: list[str]
    ranked_options: list[RankedOption] = Field(max_length=3)
    recommendation: str
    requires_approval: bool
    rationale: str


def json_schema() -> dict:
    """Schema for native structured outputs (all fields required, no extras)."""
    s = RankingOutput.model_json_schema()
    s.pop("title", None)
    s["$defs"]["RankedOption"].pop("title", None)
    s["properties"]["ranked_options"].pop("maxItems", None)  # enforced by evaluator instead
    return s


# ----------------------------------------------------------------------- dataset
def _options(world, sku, wh, allow_sub, rng):
    opts = candidate_options(world, sku, wh, HORIZON_DAYS, allow_sub)
    rng.shuffle(opts)
    out = []
    for i, o in enumerate(opts, start=1):
        out.append({"option_id": f"OPT-{i}", "kind": o.kind, "sku": o.sku, "source": o.source,
                    "lead_time_days": o.lead_time_days, "unit_cost": round(o.unit_cost, 2),
                    "fixed_cost": o.fixed_cost, "min_qty": o.min_qty, "max_qty": o.max_qty,
                    "substitute": o.substitute})
    return out


def reference(ctx: dict) -> dict:
    short, need_by = ctx["shortage_units"], ctx["need_by_day"]
    excluded, rows = [], []
    for o in ctx["options"]:
        if o["lead_time_days"] > need_by:
            excluded.append(o["option_id"])
            continue
        qty = min(max(short, o["min_qty"]), o["max_qty"])
        cost = round(qty * o["unit_cost"] + o["fixed_cost"], 2)
        rows.append({"option_id": o["option_id"], "qty": qty, "arrives_day": o["lead_time_days"],
                     "est_cost": cost, "cost_per_unit": round(cost / qty, 4), "substitute": o["substitute"]})
    rows.sort(key=lambda r: (r["cost_per_unit"], r["arrives_day"], int(r["option_id"].split("-")[1])))  # numeric id tie-break
    top = rows[:3]
    for i, r in enumerate(top, start=1):
        r["rank"] = i
    rec = top[0] if top else None
    approval = bool(rec and (rec["est_cost"] > APPROVAL_COST or rec["substitute"] or rec["qty"] < short))
    return {"shortage_units": short, "need_by_day": need_by, "excluded_option_ids": sorted(excluded),
            "ranked_options": top, "recommendation": rec["option_id"] if rec else None, "requires_approval": approval}


def generate(n: int = 60, seed: int = 5) -> list[dict]:
    rng = random.Random(seed)
    world = build_world()
    keys = list(world.positions)
    cases = []
    while len(cases) < n:
        sku, wh = rng.choice(keys)
        allow_sub = bool(world.skus[sku].substitutes) and rng.random() < 0.3
        pos = world.positions[(sku, wh)]
        short = int(pos.daily_demand * rng.uniform(0.6, 4.5))
        need_by = rng.randint(3, 12)
        opts = _options(world, sku, wh, allow_sub, rng)
        if len(opts) < 3 or all(o["lead_time_days"] > need_by for o in opts):
            continue
        ctx = {"sku": sku, "sku_name": world.skus[sku].name, "warehouse": wh, "shortage_units": short,
               "need_by_day": need_by, "substitutes_allowed": allow_sub, "options": opts}
        n_feasible = sum(o["lead_time_days"] <= need_by for o in opts)
        cases.append({"case_id": f"rank-{len(cases) + 1:03d}", "context": ctx, "expected": reference(ctx),
                      "tags": ["multi_constraint"] if n_feasible >= 4 or allow_sub else ["simple"]})
    return cases


def render_context(ctx: dict) -> str:
    return json.dumps(ctx, indent=1)


# --------------------------------------------------------------------- evaluation
def _extract_json(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    if not t.startswith("{"):
        a, b = t.find("{"), t.rfind("}")
        t = t[a:b + 1] if a != -1 and b > a else t
    return t


def evaluate(case: dict, text: str) -> tuple[bool, bool, list[dict]]:
    """Returns (schema_ok, contract_ok, violations). schema = parses + types/fields;
    contract = schema + structural rules; task = contract + every value correct."""
    v: list[dict] = []
    try:
        data = json.loads(_extract_json(text))
    except json.JSONDecodeError as e:
        return False, False, [{"code": "S01_INVALID_JSON", "field": "$", "detail": str(e)[:120]}]
    try:
        out = RankingOutput.model_validate(data)
    except ValidationError as e:
        errs = json.loads(e.json(include_url=False))
        for err in errs[:5]:
            field = ".".join(str(x) for x in err["loc"])
            code = "S02_MISSING_FIELD" if err["type"] == "missing" else "S03_EXTRA_FIELD" if err["type"] == "extra_forbidden" else "S04_WRONG_TYPE"
            if err["type"] == "too_long":
                code = "S05_TOO_MANY_OPTIONS"
            v.append({"code": code, "field": field, "detail": err["msg"][:120]})
        return False, False, v

    exp = case["expected"]
    ranked = out.ranked_options
    valid_ids = {o["option_id"] for o in case["context"]["options"]}
    # structural contract
    if [r.rank for r in ranked] != list(range(1, len(ranked) + 1)):
        v.append({"code": "C01_RANKS_NOT_CONSECUTIVE", "field": "ranked_options.rank", "detail": str([r.rank for r in ranked])})
    if any(r.option_id not in valid_ids for r in ranked) or out.recommendation not in valid_ids:
        v.append({"code": "C02_UNKNOWN_OPTION_ID", "field": "option_id", "detail": ""})
    if ranked and out.recommendation != min(ranked, key=lambda r: r.rank).option_id:
        v.append({"code": "C03_RECOMMENDATION_NOT_RANK1", "field": "recommendation", "detail": ""})
    contract_ok = not v
    # task correctness
    if out.shortage_units != exp["shortage_units"] or out.need_by_day != exp["need_by_day"]:
        v.append({"code": "T01_WRONG_ECHO", "field": "shortage_units/need_by_day", "detail": ""})
    if sorted(out.excluded_option_ids) != exp["excluded_option_ids"]:
        v.append({"code": "T02_WRONG_EXCLUSIONS", "field": "excluded_option_ids", "detail": f"got {sorted(out.excluded_option_ids)} exp {exp['excluded_option_ids']}"})
    if [r.option_id for r in sorted(ranked, key=lambda r: r.rank)] != [r["option_id"] for r in exp["ranked_options"]]:
        v.append({"code": "T03_WRONG_ORDER", "field": "ranked_options", "detail": f"got {[r.option_id for r in ranked]} exp {[r['option_id'] for r in exp['ranked_options']]}"})
    exp_by_id = {r["option_id"]: r for r in exp["ranked_options"]}
    for r in ranked:
        e = exp_by_id.get(r.option_id)
        if not e:
            continue
        if r.qty != e["qty"]:
            v.append({"code": "T04_WRONG_QTY", "field": f"{r.option_id}.qty", "detail": f"{r.qty} vs {e['qty']}"})
        if abs(r.est_cost - e["est_cost"]) > max(1.0, 0.01 * e["est_cost"]):
            v.append({"code": "T05_WRONG_COST", "field": f"{r.option_id}.est_cost", "detail": f"{r.est_cost} vs {e['est_cost']}"})
    if out.requires_approval != exp["requires_approval"]:
        v.append({"code": "T06_WRONG_APPROVAL", "field": "requires_approval", "detail": ""})
    return True, contract_ok, v


def save_dataset(path: Path, cases: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(c) for c in cases) + "\n")
