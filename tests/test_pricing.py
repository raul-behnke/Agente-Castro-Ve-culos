"""Testes da tabela de preços + cálculo de custo OpenAI (USD + BRL)."""
import math

from zoi_agent.config import settings
from zoi_agent.telemetry import pricing


def test_cost_gpt4o_basic_usd_brl(monkeypatch) -> None:
    monkeypatch.setattr(settings, "usd_brl_rate", 5.0)
    # 1M input @2.50 + 1M output @10.00 = 12.50 USD ; BRL = 62.5
    c = pricing.cost_for_tokens(
        model="gpt-4o", input_tokens=1_000_000, output_tokens=1_000_000
    )
    assert c.cost_usd == 12.5
    assert c.cost_brl == 62.5
    assert c.usd_brl_rate == 5.0
    assert c.pricing_version


def test_cost_gpt4o_mini() -> None:
    c = pricing.cost_for_tokens(
        model="gpt-4o-mini", input_tokens=1_000_000, output_tokens=1_000_000
    )
    assert c.cost_usd == 0.75


def test_cost_cached_input_discount() -> None:
    c = pricing.cost_for_tokens(
        model="gpt-4o",
        input_tokens=1_000_000,
        output_tokens=0,
        cached_input_tokens=1_000_000,
    )
    assert c.cost_usd == 1.25


def test_cost_reasoning_tokens() -> None:
    # modelo sem preço de reasoning: ignora reasoning no custo
    c = pricing.cost_for_tokens(
        model="gpt-4o", input_tokens=0, output_tokens=0, reasoning_tokens=1_000_000
    )
    assert c.cost_usd == 0.0


def test_cost_prefix_match() -> None:
    c = pricing.cost_for_tokens(
        model="gpt-4o-2024-99-99", input_tokens=1_000_000, output_tokens=0
    )
    assert c.cost_usd == 2.5


def test_cost_unknown_model_none() -> None:
    assert pricing.cost_for_tokens(
        model="modelo-inexistente", input_tokens=10, output_tokens=10
    ) is None


def test_audio_seconds_ceil_minute(monkeypatch) -> None:
    monkeypatch.setattr(settings, "usd_brl_rate", 5.0)
    # 90s -> ceil(1.5)=2 min * 0.006 = 0.012 USD ; BRL 0.06
    c = pricing.cost_for_audio_seconds(model="whisper-1", audio_seconds=90)
    assert c.cost_usd == round(2 * 0.006, 8)
    assert c.cost_brl == round(2 * 0.006 * 5.0, 8)
    assert math.isclose(c.cost_usd, 0.012)


def test_audio_unknown_model_none() -> None:
    assert pricing.cost_for_audio_seconds(model="gpt-4o", audio_seconds=60) is None
