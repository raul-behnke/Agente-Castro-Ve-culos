"""Tabela de preços OpenAI + cálculo de custo (USD + BRL).

Contrato canônico da frota (CONTRATO_EVENTOS_CANONICO.md §4 + addendum B do
PLANO_ADEQUACAO_TELEMETRIA_CASTRO.md): o agente calcula custo em DOIS lugares —
aqui (local) grava `cost_usd` + `cost_brl` + `usd_brl_rate` + `pricing_version`;
o Hub recalcula a partir dos tokens crus para reconciliação.

Fórmula (idêntica nos dois lados):
    cost_usd = input/1e6 * price(input) + output/1e6 * price(output)
             + reasoning/1e6 * price(reasoning)        # se houver
    cost_brl = cost_usd * usd_brl_rate
    whisper: cost_usd = ceil(audio_seconds/60) * price(audio_minute)
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass

from zoi_agent.config import settings
from zoi_agent.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True)
class ModelPrice:
    # USD por 1M tokens
    input: float = 0.0
    output: float = 0.0
    cached_input: float | None = None  # input cacheado (desconto), se aplicável
    reasoning: float | None = None  # modelos reasoning (gpt-5-mini)
    # USD por minuto (modelos de áudio, ex: whisper-1)
    per_minute: float | None = None


@dataclass(frozen=True)
class Cost:
    """Resultado de custo no envelope canônico."""

    cost_usd: float
    cost_brl: float
    usd_brl_rate: float
    pricing_version: str


# Preços default (USD / 1M tokens, salvo per_minute em USD/min).
_DEFAULT_PRICES: dict[str, ModelPrice] = {
    "gpt-4o": ModelPrice(input=2.50, output=10.00, cached_input=1.25),
    "gpt-4o-2024-08-06": ModelPrice(input=2.50, output=10.00, cached_input=1.25),
    "gpt-4o-mini": ModelPrice(input=0.15, output=0.60, cached_input=0.075),
    "gpt-4o-mini-2024-07-18": ModelPrice(input=0.15, output=0.60, cached_input=0.075),
    "whisper-1": ModelPrice(per_minute=0.006),
}


def _load_overrides() -> dict[str, ModelPrice]:
    raw = getattr(settings, "model_prices_json", "") or ""
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except Exception as e:  # pragma: no cover - defensivo
        log.warning("model_prices_json_invalid", err=str(e))
        return {}
    out: dict[str, ModelPrice] = {}
    for model, p in (data or {}).items():
        if not isinstance(p, dict):
            continue
        out[model] = ModelPrice(
            input=float(p.get("input", 0.0)),
            output=float(p.get("output", 0.0)),
            cached_input=(float(p["cached_input"]) if p.get("cached_input") is not None else None),
            reasoning=(float(p["reasoning"]) if p.get("reasoning") is not None else None),
            per_minute=(float(p["per_minute"]) if p.get("per_minute") is not None else None),
        )
    return out


_PRICES: dict[str, ModelPrice] = {**_DEFAULT_PRICES, **_load_overrides()}


def usd_brl_rate() -> float:
    return float(getattr(settings, "usd_brl_rate", 5.40) or 5.40)


def pricing_version() -> str:
    return str(getattr(settings, "pricing_version", "") or "default")


def get_price(model: str) -> ModelPrice | None:
    if model in _PRICES:
        return _PRICES[model]
    for key, price in _PRICES.items():  # match por prefixo (ex: gpt-4o-2024-XX -> gpt-4o)
        if model.startswith(key):
            return price
    return None


def _wrap(cost_usd: float) -> Cost:
    rate = usd_brl_rate()
    return Cost(
        cost_usd=round(cost_usd, 8),
        cost_brl=round(cost_usd * rate, 8),
        usd_brl_rate=rate,
        pricing_version=pricing_version(),
    )


def cost_for_tokens(
    *,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_input_tokens: int = 0,
    reasoning_tokens: int = 0,
) -> Cost | None:
    """Custo de uma chamada de texto (USD+BRL). None se modelo sem preço."""
    price = get_price(model)
    if price is None:
        log.warning("price_missing_for_model", model=model)
        return None
    non_cached_input = max(0, input_tokens - cached_input_tokens)
    cost = (non_cached_input / 1_000_000) * price.input
    cost += (output_tokens / 1_000_000) * price.output
    if cached_input_tokens and price.cached_input is not None:
        cost += (cached_input_tokens / 1_000_000) * price.cached_input
    elif cached_input_tokens:
        cost += (cached_input_tokens / 1_000_000) * price.input
    if reasoning_tokens and price.reasoning is not None:
        cost += (reasoning_tokens / 1_000_000) * price.reasoning
    return _wrap(cost)


def cost_for_audio_seconds(*, model: str, audio_seconds: float) -> Cost | None:
    """Custo de transcrição: ceil(segundos/60) * preço/min (contrato §4)."""
    price = get_price(model)
    if price is None or price.per_minute is None:
        return None
    minutes = math.ceil(max(0.0, audio_seconds) / 60.0)
    return _wrap(minutes * price.per_minute)


def cost_for_audio_minutes(*, model: str, minutes: float) -> Cost | None:
    return cost_for_audio_seconds(model=model, audio_seconds=minutes * 60.0)
