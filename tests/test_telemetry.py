"""Testes da camada de telemetria: extração de usage + métricas (persist=false)."""
from types import SimpleNamespace

import pytest

from zoi_agent import metrics
from zoi_agent.config import settings
from zoi_agent.llm import _extract_usage
from zoi_agent.telemetry import context as turn_ctx
from zoi_agent.telemetry import events as tel


def _counter_value(counter, **labels) -> float:
    return counter.labels(**labels)._value.get()


def test_extract_usage_full() -> None:
    resp = SimpleNamespace(
        usage=SimpleNamespace(
            prompt_tokens=120,
            completion_tokens=30,
            total_tokens=150,
            prompt_tokens_details=SimpleNamespace(cached_tokens=40),
        )
    )
    assert _extract_usage(resp) == (120, 30, 150, 40)


def test_extract_usage_missing() -> None:
    assert _extract_usage(SimpleNamespace()) == (0, 0, 0, 0)


def test_extract_usage_total_fallback() -> None:
    resp = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5, total_tokens=0)
    )
    # total ausente -> soma input+output
    assert _extract_usage(resp) == (10, 5, 15, 0)


@pytest.mark.asyncio
async def test_record_llm_call_metrics_and_envelope(monkeypatch) -> None:
    monkeypatch.setattr(settings, "telemetry_persist", False)
    monkeypatch.setattr(settings, "usd_brl_rate", 5.0)
    before_calls = _counter_value(metrics.LLM_CALLS_TOTAL, model="gpt-4o", component="unit")
    before_usd = _counter_value(metrics.LLM_COST_USD_TOTAL, model="gpt-4o", component="unit")
    before_brl = _counter_value(metrics.LLM_COST_BRL_TOTAL, model="gpt-4o", component="unit")
    before_llm_evt = _counter_value(metrics.EVENTS_TOTAL, event_type=tel.LLM_CALL)
    eid = await tel.record_llm_call(
        component="unit",
        model="gpt-4o",
        input_tokens=1_000_000,
        output_tokens=0,
        total_tokens=1_000_000,
    )
    # event_id é UUID válido
    assert len(eid) == 36 and eid.count("-") == 4
    assert _counter_value(metrics.LLM_CALLS_TOTAL, model="gpt-4o", component="unit") == before_calls + 1
    # 1M input gpt-4o = $2.50 USD ; R$ 12.50
    assert round(_counter_value(metrics.LLM_COST_USD_TOTAL, model="gpt-4o", component="unit") - before_usd, 4) == 2.5
    assert round(_counter_value(metrics.LLM_COST_BRL_TOTAL, model="gpt-4o", component="unit") - before_brl, 4) == 12.5
    # eco como evento canônico LLM_CALL
    assert _counter_value(metrics.EVENTS_TOTAL, event_type=tel.LLM_CALL) == before_llm_evt + 1


@pytest.mark.asyncio
async def test_record_llm_call_whisper_emits_transcription(monkeypatch) -> None:
    monkeypatch.setattr(settings, "telemetry_persist", False)
    before = _counter_value(metrics.EVENTS_TOTAL, event_type=tel.WHISPER_TRANSCRIPTION)
    await tel.record_llm_call(
        component="voice",
        model="whisper-1",
        input_tokens=0,
        output_tokens=0,
        total_tokens=0,
        audio_seconds=42.0,
    )
    assert _counter_value(metrics.EVENTS_TOTAL, event_type=tel.WHISPER_TRANSCRIPTION) == before + 1


@pytest.mark.asyncio
async def test_record_event_metric_and_id(monkeypatch) -> None:
    monkeypatch.setattr(settings, "telemetry_persist", False)
    before = _counter_value(metrics.EVENTS_TOTAL, event_type=tel.HANDOFF_CREATED)
    eid = await tel.record_event(tel.HANDOFF_CREATED, contact_id="c1", payload={"x": 1})
    assert _counter_value(metrics.EVENTS_TOTAL, event_type=tel.HANDOFF_CREATED) == before + 1
    assert isinstance(eid, str) and len(eid) == 36


class _FakeSession:
    def __init__(self, sink: list) -> None:
        self._sink = sink

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def begin(self):
        return self

    def add(self, obj) -> None:
        self._sink.append(obj)


def _fake_factory(sink: list):
    def maker():  # sessionmaker: chamado como factory() no código
        return _FakeSession(sink)

    def get_factory():  # substitui get_session_factory()
        return maker

    return get_factory


@pytest.mark.asyncio
async def test_event_envelope_persisted(monkeypatch) -> None:
    """Valida envelope canônico gravado: event_id único + client/agent + occurred_at."""
    monkeypatch.setattr(settings, "telemetry_persist", True)
    monkeypatch.setattr(settings, "telemetry_client", "castro")
    monkeypatch.setattr(settings, "telemetry_agent", "leonardo-castro")
    rows: list = []
    monkeypatch.setattr(tel, "get_session_factory", _fake_factory(rows))

    eid = await tel.record_event(
        tel.CONVERSATION_COMPLETED, contact_id="c1", payload={"terminal_reason": "x"}
    )
    assert len(rows) == 1
    row = rows[0]
    assert row.event_id == eid
    assert row.schema_version == 1
    assert row.client == "castro"
    assert row.agent == "leonardo-castro"
    assert row.event_type == "CONVERSATION_COMPLETED"
    assert row.occurred_at is not None


@pytest.mark.asyncio
async def test_llm_call_persists_cost_brl(monkeypatch) -> None:
    """Valida llm_calls com custo BRL > 0 + event_id + tokens crus."""
    monkeypatch.setattr(settings, "telemetry_persist", True)
    monkeypatch.setattr(settings, "usd_brl_rate", 5.0)
    rows: list = []
    monkeypatch.setattr(tel, "get_session_factory", _fake_factory(rows))

    await tel.record_llm_call(
        component="updater",
        model="gpt-4o",
        input_tokens=1_000_000,
        output_tokens=0,
        total_tokens=1_000_000,
    )
    # rows: 1 LLMCall + 1 Event (eco LLM_CALL)
    llm_rows = [r for r in rows if r.__class__.__name__ == "LLMCall"]
    assert len(llm_rows) == 1
    r = llm_rows[0]
    assert r.cost_usd == 2.5
    assert r.cost_brl == 12.5
    assert r.usd_brl_rate == 5.0
    assert r.pricing_version
    assert r.input_tokens == 1_000_000
    assert len(r.event_id) == 36


@pytest.mark.asyncio
async def test_whisper_persists_audio_seconds(monkeypatch) -> None:
    monkeypatch.setattr(settings, "telemetry_persist", True)
    monkeypatch.setattr(settings, "usd_brl_rate", 5.0)
    rows: list = []
    monkeypatch.setattr(tel, "get_session_factory", _fake_factory(rows))

    await tel.record_llm_call(
        component="voice",
        model="whisper-1",
        input_tokens=0,
        output_tokens=0,
        total_tokens=0,
        audio_seconds=90.0,
    )
    llm_rows = [r for r in rows if r.__class__.__name__ == "LLMCall"]
    assert len(llm_rows) == 1
    r = llm_rows[0]
    assert r.audio_seconds == 90.0
    # 90s -> 2 min * 0.006 = 0.012 USD ; BRL 0.06
    assert r.cost_usd == round(2 * 0.006, 8)
    assert r.cost_brl == round(2 * 0.006 * 5.0, 8)
    evt_rows = [r for r in rows if r.__class__.__name__ == "Event"]
    assert evt_rows and evt_rows[0].event_type == "WHISPER_TRANSCRIPTION"


def test_canonical_event_names() -> None:
    assert tel.CONVERSATION_STARTED == "CONVERSATION_STARTED"
    assert tel.CONVERSATION_COMPLETED == "CONVERSATION_COMPLETED"
    assert tel.OPPORTUNITY_CREATED == "OPPORTUNITY_CREATED"
    assert tel.OPPORTUNITY_UPDATED == "OPPORTUNITY_UPDATED"
    assert not hasattr(tel, "AGENT_STARTED")
    assert not hasattr(tel, "CONVERSATION_CLOSED")
    assert not hasattr(tel, "OPPORTUNITY_LINKED")


def test_turn_context_roundtrip() -> None:
    turn_ctx.set_turn_context(contact_id="c9", conversation_id="conv9")
    assert turn_ctx.get_contact_id() == "c9"
    assert turn_ctx.get_conversation_id() == "conv9"
    turn_ctx.clear_turn_context()
    assert turn_ctx.get_contact_id() is None
