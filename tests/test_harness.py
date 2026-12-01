import json

import pytest

from evalgate import core, review
from evalgate.tasks import supply_ranking as task

CASES, _ = core.load_dataset("supply_ranking", "golden_v1.1")


def oracle_text(case):
    e = dict(case["expected"])
    e["ranked_options"] = [{k: v for k, v in r.items() if k != "substitute"} for r in e["ranked_options"]]
    e["rationale"] = "ok"
    return json.dumps(e)


def test_reference_answers_pass_every_case():
    for c in CASES:
        schema_ok, contract_ok, v = task.evaluate(c, oracle_text(c))
        assert schema_ok and contract_ok and not v, (c["case_id"], v)


@pytest.mark.parametrize("mutate,code", [
    (lambda d: d.update(recommendation="Transfer from WH-TX (OPT-3)"), "C02_UNKNOWN_OPTION_ID"),
    (lambda d: d["ranked_options"][0].update(note="cheapest"), "S03_EXTRA_FIELD"),
    (lambda d: d["ranked_options"].reverse(), "C01_RANKS_NOT_CONSECUTIVE"),
    (lambda d: d.update(requires_approval=not d["requires_approval"]), "T06_WRONG_APPROVAL"),
])
def test_evaluator_catches_planted_defects(mutate, code):
    c = next(c for c in CASES if len(c["expected"]["ranked_options"]) >= 2)
    d = json.loads(oracle_text(c))
    mutate(d)
    _, _, v = task.evaluate(c, json.dumps(d))
    assert code in {x["code"] for x in v}


def test_two_json_objects_is_invalid():
    c = CASES[0]
    _, _, v = task.evaluate(c, oracle_text(c) + "\n\nCorrection:\n" + oracle_text(c))
    assert v[0]["code"] == "S01_INVALID_JSON"


def test_markdown_fenced_json_is_accepted():
    c = CASES[0]
    schema_ok, _, _ = task.evaluate(c, "```json\n" + oracle_text(c) + "\n```")
    assert schema_ok


def test_replay_reproduces_champion_and_gate_blocks_rollback(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "DB", tmp_path / "t.db")
    champ, m = core.run_suite("supply_ranking", "1.3.0", "claude-haiku-5-5", "golden_v1.1", mode="replay")
    assert m["task_accuracy"] == 1.0 and m["schema_compliance"] == 1.0
    old, _ = core.run_suite("supply_ranking", "1.0.0", "claude-haiku-5-5", "golden_v1.1", mode="replay")
    ok, reasons = review.gate(old, champ)
    assert not ok and any("regressed" in r for r in reasons)
    ok, _ = review.gate(champ, champ)
    assert ok
