"""Repositório append-only de telemetria: chamadas LLM/Whisper + eventos canônicos.

Envelope e vocabulário seguem o CONTRATO_EVENTOS_CANONICO.md (v1, schema_version=1).
Best-effort por definição: qualquer exceção é logada e engolida — telemetria NUNCA
pode derrubar um turno. Persistência condicionada a settings.telemetry_persist.
Métricas Prometheus são sempre incrementadas (independe do DB).
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from zoi_agent.config import settings
from zoi_agent.db.engine import get_session_factory
from zoi_agent.db.models import Event as EventRow
from zoi_agent.db.models import LLMCall as LLMCallRow
from zoi_agent.logging import get_logger
from zoi_agent.metrics import (
    EVENTS_TOTAL,
    LLM_CALLS_TOTAL,
    LLM_COST_BRL_TOTAL,
    LLM_COST_USD_TOTAL,
    LLM_TOKENS_TOTAL,
)
from zoi_agent.telemetry import context as turn_ctx
from zoi_agent.telemetry.pricing import cost_for_audio_seconds, cost_for_tokens

# Vocabulário canônico de event_type (CONTRATO §3).
CONVERSATION_STARTED = "CONVERSATION_STARTED"
CONVERSATION_COMPLETED = "CONVERSATION_COMPLETED"
CONVERSATION_ABANDONED = "CONVERSATION_ABANDONED"
MESSAGE_RECEIVED = "MESSAGE_RECEIVED"
MESSAGE_SENT = "MESSAGE_SENT"
HANDOFF_CREATED = "HANDOFF_CREATED"
APPOINTMENT_CREATED = "APPOINTMENT_CREATED"
WHISPER_TRANSCRIPTION = "WHISPER_TRANSCRIPTION"
LLM_CALL = "LLM_CALL"
OPPORTUNITY_CREATED = "OPPORTUNITY_CREATED"
OPPORTUNITY_UPDATED = "OPPORTUNITY_UPDATED"
FOLLOWUP_STARTED = "FOLLOWUP_STARTED"
FOLLOWUP_FINISHED = "FOLLOWUP_FINISHED"

log = get_logger(__name__)


def _new_event_id() -> str:
    return str(uuid.uuid4())


def _utc_now() -> datetime:
    return datetime.now(UTC)


async def record_llm_call(
    *,
    component: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    total_tokens: int,
    cached_input_tokens: int = 0,
    reasoning_tokens: int = 0,
    audio_seconds: float | None = None,
    latency_ms: int | None = None,
    contact_id: str | None = None,
    conversation_id: str | None = None,
) -> str:
    """Registra 1 chamada LLM/Whisper: métricas + linha em llm_calls (custo USD+BRL).
    Retorna o event_id gerado (idempotência canônica)."""
    cid = contact_id or turn_ctx.get_contact_id()
    conv = conversation_id or turn_ctx.get_conversation_id()
    event_id = _new_event_id()

    if audio_seconds is not None:
        cost = cost_for_audio_seconds(model=model, audio_seconds=audio_seconds)
    else:
        cost = cost_for_tokens(
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cached_input_tokens,
            reasoning_tokens=reasoning_tokens,
        )

    # Métricas (sempre)
    try:
        LLM_CALLS_TOTAL.labels(model=model, component=component).inc()
        LLM_TOKENS_TOTAL.labels(model=model, component=component, kind="input").inc(input_tokens)
        LLM_TOKENS_TOTAL.labels(model=model, component=component, kind="output").inc(output_tokens)
        if cached_input_tokens:
            LLM_TOKENS_TOTAL.labels(
                model=model, component=component, kind="cached_input"
            ).inc(cached_input_tokens)
        if reasoning_tokens:
            LLM_TOKENS_TOTAL.labels(
                model=model, component=component, kind="reasoning"
            ).inc(reasoning_tokens)
        if cost is not None:
            LLM_COST_USD_TOTAL.labels(model=model, component=component).inc(cost.cost_usd)
            LLM_COST_BRL_TOTAL.labels(model=model, component=component).inc(cost.cost_brl)
    except Exception as e:  # pragma: no cover - defensivo
        log.warning("llm_metrics_failed", err=str(e))

    log.info(
        "llm_usage",
        component=component,
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        cached_input_tokens=cached_input_tokens,
        reasoning_tokens=reasoning_tokens,
        audio_seconds=audio_seconds,
        cost_usd=(cost.cost_usd if cost else None),
        cost_brl=(cost.cost_brl if cost else None),
        latency_ms=latency_ms,
        contact_id=cid,
    )

    if settings.telemetry_persist:
        try:
            factory = get_session_factory()
            async with factory() as s:
                async with s.begin():
                    s.add(
                        LLMCallRow(
                            event_id=event_id,
                            contact_id=cid,
                            conversation_id=conv,
                            component=component,
                            model=model,
                            input_tokens=input_tokens,
                            output_tokens=output_tokens,
                            total_tokens=total_tokens,
                            cached_input_tokens=cached_input_tokens,
                            reasoning_tokens=reasoning_tokens,
                            audio_seconds=audio_seconds,
                            cost_usd=(cost.cost_usd if cost else None),
                            cost_brl=(cost.cost_brl if cost else None),
                            usd_brl_rate=(cost.usd_brl_rate if cost else None),
                            pricing_version=(cost.pricing_version if cost else None),
                            latency_ms=latency_ms,
                        )
                    )
        except Exception as e:
            log.warning("llm_call_persist_failed", err=str(e))

    # Eco como evento canônico (LLM_CALL / WHISPER_TRANSCRIPTION) p/ o Hub.
    payload: dict[str, Any] = {
        "component": component,
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "cost_usd": (cost.cost_usd if cost else None),
        "cost_brl": (cost.cost_brl if cost else None),
        "usd_brl_rate": (cost.usd_brl_rate if cost else None),
        "pricing_version": (cost.pricing_version if cost else None),
        "latency_ms": latency_ms,
    }
    if reasoning_tokens:
        payload["reasoning_tokens"] = reasoning_tokens
    if audio_seconds is not None:
        payload["audio_seconds"] = audio_seconds
        evt_type = WHISPER_TRANSCRIPTION
    else:
        evt_type = LLM_CALL
    await record_event(
        evt_type,
        contact_id=cid,
        conversation_id=conv,
        payload=payload,
        event_id=event_id,
    )
    return event_id


async def record_event(
    event_type: str,
    *,
    contact_id: str | None = None,
    conversation_id: str | None = None,
    payload: dict[str, Any] | None = None,
    event_id: str | None = None,
) -> str:
    """Registra 1 evento sob o envelope canônico. Retorna event_id."""
    cid = contact_id or turn_ctx.get_contact_id()
    conv = conversation_id or turn_ctx.get_conversation_id()
    eid = event_id or _new_event_id()
    try:
        EVENTS_TOTAL.labels(event_type=event_type).inc()
    except Exception as e:  # pragma: no cover
        log.warning("event_metric_failed", err=str(e))

    if not settings.telemetry_persist:
        return eid
    try:
        factory = get_session_factory()
        async with factory() as s:
            async with s.begin():
                s.add(
                    EventRow(
                        event_id=eid,
                        schema_version=1,
                        client=settings.telemetry_client,
                        agent=settings.telemetry_agent,
                        contact_id=cid,
                        conversation_id=conv,
                        event_type=event_type,
                        payload=payload or {},
                        occurred_at=_utc_now(),
                    )
                )
    except Exception as e:
        log.warning("event_persist_failed", event_type=event_type, err=str(e))
    return eid
