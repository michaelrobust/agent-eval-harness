# evalgate - prompt evaluation harness for agentic supply-chain reasoning

A small, opinionated harness for shipping prompt and model changes safely:
**versioned prompts + versioned golden dataset -> runner -> trace store -> deterministic evaluators ->
clustered review queue -> failure-mode registry -> CI promotion gate.**

The bundled task (`supply_ranking`) is a multi-step reasoning step from the
[supply-exception-agent](https://github.com/michaelrobust/supply-exception-agent): given a shortage and a list of supply options, the
model must exclude late options, size each option (MOQ / max qty), cost it, rank by cost per unit,
recommend one and set the approval flag - as structured JSON. Every answer is checked against a
deterministic reference, so there is no LLM-as-judge noise.

## Results (60-case golden set, `golden_v1.1`)

Full table: [RESULTS.md](RESULTS.md) - gate decisions: [PROMOTION_LOG.md](PROMOTION_LOG.md).

| release | change | Haiku 5.5 schema / task | Haiku $/run, p95 | Sonnet 5.5 task | gate |
|---|---|---|---|---|---|
| 1.0.0 | first draft | 85.0% / 13.3% | $0.00089, 10.5 s | 43.3% | champion |
| 1.1.0 | explicit output contract (cycle 1) | 100% / 56.7% | $0.00064, 7.1 s | - | PROMOTE |
| 1.2.0 | explicit ranking / sizing / approval rules (cycle 2) | 100% / **100%** | **$0.00053, 4.6 s** | 98.3% | PROMOTE |
| 1.3.0 | native structured outputs (cycle 3) | 100% / 100% | $0.00060, 5.2 s | 96.7% | PROMOTE |

What the feedback cycles found (from `evalgate review`, i.e. clustered violations, not case-by-case reading):

- **Cycle 1** - 52 failed cases collapsed into 13 clusters. 69% of failures: `recommendation` written as
  prose instead of an option id; plus extra keys and wrong types. Fix: closed output contract.
- **Cycle 2** - 26 failures, 4 clusters. **76% were wrong ordering caused by an ambiguous ranking
  instruction** ("best" - the model preferred same-SKU or faster options over cheaper ones). Fix: state the
  ranking key, tie-break, sizing and approval rules as steps. Task accuracy 56.7% -> 100%.
- **Cycle 3** - Sonnet occasionally *self-corrected after answering* ("Correction:" + a second JSON object),
  which breaks parsers. Fix: native structured outputs (constrained decoding). Side effect recorded as
  open failure mode FR-008: Sonnet can no longer fix a tie-break it notices mid-answer (2/60); Haiku unaffected.
- The review also caught a **harness bug**: the reference broke ties lexicographically (`OPT-10` < `OPT-3`)
  while the prompt says numeric. Fixed in `golden_v1.1`, logged as FR-006.

Cost / latency (same suite, same release):

- Clearer prompts were also cheaper: Haiku output tokens 1570 -> 776 per run, **cost -40%, p95 10.5 s -> 4.6 s**.
- **Haiku 5.5 vs Sonnet 5.5: 100% vs 98.3% task accuracy at 94% lower cost per run** (p95 4.6 s vs 5.1 s).
  The gate blocks a switch to Sonnet (`cost per run +1485%`) because it buys no quality.

## How it works

```
prompts/<task>/<semver>.yaml      versioned prompt: status, parent, change_reason, native_schema
datasets/<task>/<name>.jsonl      golden cases with deterministic reference answers (sha256 recorded per run)
evalgate/providers.py             Anthropic provider (+ optional local MLX provider), record/replay cassettes
evalgate/core.py                  runner, metrics, SQLite trace store (traces.db: runs + per-case results)
evalgate/tasks/supply_ranking.py  task pack: dataset generator, output contract, evaluators
evalgate/review.py                violation clustering, review queue, failure registry, promotion gate
failure_registry.yaml             FR-001..FR-008: code, root cause, introduced/fixed version, regression cases
gate.yaml                         floors (schema/contract >= 90%), max regression 2 pp, max cost +50%
```

Metrics: **schema compliance** (valid JSON + types + no extra keys), **contract compliance** (+ ranks
consecutive, known option ids, recommendation = rank 1), **task accuracy** (+ every value correct),
p50/p95 latency, tokens and cost per run.

Promotion gate (`evalgate gate --candidate <run> --champion <run>`, exit 1 = block) fails a release if
any floor is missed, any metric regresses more than 2 pp, cost per run rises more than 50%, or **any
regression case of a fixed failure mode fails again**. CI runs the suite in replay mode and the gate on
every pull request (`.github/workflows/eval-gate.yml`).

## Run it

```bash
make setup                 # venv + deps (installs supply-exception-agent from GitHub)
make test                  # evaluator, gate and replay tests
make demo                  # replay the champion release - free, no API key
make review RUN=<run_id>   # clustered review queue
make report                # rebuild RESULTS.md from traces.db
.venv/bin/python -m evalgate run --prompt 1.3.0 --model claude-haiku-5-5 --mode cache   # live (needs ANTHROPIC_API_KEY)
```

## Notes and limits

- One task, 60 synthetic cases; prompts were iterated on this same set, so treat numbers as development
  results. A held-out set is the next step (see the agent repo for the dev / holdout protocol).
- The local MLX provider (Qwen3-8B 4-bit via mlx-lm) is included but was not benchmarked end to end.
- No LangSmith dependency: traces live in SQLite so the harness runs offline and in CI; exporting to an
  observability backend is a thin adapter on `results`.

## Related projects

One principle across all four: the LLM turns unstructured input (emails, questions, sales notes) into
typed, validated structure; solvers and ML models compute the numbers; deterministic evals decide what ships.

- [supply-exception-agent](https://github.com/michaelrobust/supply-exception-agent) - tool-using agent: supplier emails -> approval-ready PO/TO plans (OR-Tools MILP)
- [agent-eval-harness](https://github.com/michaelrobust/agent-eval-harness) - versioned prompts, golden sets, failure registry and CI promotion gate
- [demand-forecast-sop](https://github.com/michaelrobust/demand-forecast-sop) - quantile demand forecasting with LLM-structured sales intelligence
- [whatif-planner](https://github.com/michaelrobust/whatif-planner) - natural-language what-if scenarios on a production & distribution LP

License: MIT
