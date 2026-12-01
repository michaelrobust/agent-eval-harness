"""Two model providers behind one interface, with record/replay.

- AnthropicProvider: Claude via the official SDK (API cost from a versioned price table)
- MLXProvider: a self-hosted open-weight model (HuggingFace / mlx-community) on Apple silicon.
  API cost is $0; we still report latency and tokens so the trade-off is visible.

Every completion is cached in cassettes/ keyed by (provider, model, request) so suites can be
re-run offline and deterministically (greedy decoding for the local model).
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CASSETTES = ROOT / "cassettes"

PRICE_TABLE_VERSION = "2026-11-03"
PRICES = {  # USD per 1M tokens
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
}


@dataclass
class Completion:
    text: str
    input_tokens: int
    output_tokens: int
    latency_ms: float
    cost_usd: float
    replayed: bool


def _key(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:24]


class Provider:
    name: str
    model: str

    def __init__(self, mode: str = "replay"):
        self.mode = mode
        CASSETTES.mkdir(exist_ok=True)

    def _complete(self, system: str, user: str, schema: dict | None) -> Completion:
        raise NotImplementedError

    def complete(self, system: str, user: str, schema: dict | None = None) -> Completion:
        payload = {"provider": self.name, "model": self.model, "system": system, "user": user, "schema": schema}
        path = CASSETTES / f"{_key(payload)}.json"
        if self.mode == "replay" or (self.mode == "cache" and path.exists()):
            if not path.exists():
                raise RuntimeError(f"no cassette for {self.model}; run with --mode record")
            d = json.loads(path.read_text())
            return Completion(**{**d, "replayed": True})
        c = self._complete(system, user, schema)
        if self.mode in ("record", "cache"):
            path.write_text(json.dumps({k: v for k, v in c.__dict__.items() if k != "replayed"}))
        return c


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, model: str = "claude-haiku-5-5", mode: str = "replay", effort: str = "low"):
        super().__init__(mode)
        self.model, self.effort = model, effort
        self._client = None
        if mode != "replay":
            import anthropic
            key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip() or None
            self._client = anthropic.Anthropic(api_key=key, max_retries=3, timeout=120.0)

    def _complete(self, system, user, schema):
        out_cfg: dict = {"effort": self.effort}
        if schema is not None:  # native structured output (constrained decoding)
            out_cfg["format"] = {"type": "json_schema", "schema": schema}
        t0 = time.perf_counter()
        msg = self._client.messages.create(model=self.model, max_tokens=4000, system=system,
                                           messages=[{"role": "user", "content": user}], output_config=out_cfg)
        ms = (time.perf_counter() - t0) * 1000
        text = "".join(b.text for b in msg.content if b.type == "text")
        pin, pout = PRICES[self.model]
        cost = (msg.usage.input_tokens * pin + msg.usage.output_tokens * pout) / 1e6
        return Completion(text, msg.usage.input_tokens, msg.usage.output_tokens, ms, cost, False)


class MLXProvider(Provider):
    """Self-hosted open-weight model via mlx-lm (Metal GPU). One process-wide model, serialized."""

    name = "mlx"
    _lock = threading.Lock()
    _loaded: dict = {}

    def __init__(self, model: str = "mlx-community/Qwen3-8B-4bit", mode: str = "replay", max_tokens: int = 1500):
        super().__init__(mode)
        self.model, self.max_tokens = model, max_tokens

    def _load(self):
        if self.model not in self._loaded:
            from mlx_lm import load
            self._loaded[self.model] = load(self.model)
        return self._loaded[self.model]

    def _complete(self, system, user, schema):
        from mlx_lm import generate
        with self._lock:
            model, tok = self._load()
            msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
            prompt = tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False, enable_thinking=False)
            n_in = len(tok.encode(prompt))
            t0 = time.perf_counter()
            text = generate(model, tok, prompt=prompt, max_tokens=self.max_tokens, verbose=False)  # greedy
            ms = (time.perf_counter() - t0) * 1000
            n_out = len(tok.encode(text))
        return Completion(text, n_in, n_out, ms, 0.0, False)


def make_provider(spec: str, mode: str) -> Provider:
    """spec: 'claude-haiku-5-5' | 'claude-sonnet-5-5' | 'mlx:mlx-community/Qwen3-8B-4bit'"""
    if spec.startswith("mlx:"):
        return MLXProvider(spec[4:], mode)
    return AnthropicProvider(spec, mode)
