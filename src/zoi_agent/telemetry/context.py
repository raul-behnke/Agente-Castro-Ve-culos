"""Contexto de turno via contextvars.

Carrega contact_id / conversation_id pelo pipeline async sem poluir a assinatura
de cada função LLM. Lido por `llm.py` e pela camada de eventos na hora de
persistir custo/telemetria. Espelha o padrão já usado pelo structlog.
"""
from __future__ import annotations

import contextvars

_contact_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "zoi_contact_id", default=None
)
_conversation_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "zoi_conversation_id", default=None
)


def set_turn_context(*, contact_id: str | None, conversation_id: str | None = None) -> None:
    _contact_id.set(contact_id)
    _conversation_id.set(conversation_id)


def set_conversation_id(conversation_id: str | None) -> None:
    _conversation_id.set(conversation_id)


def get_contact_id() -> str | None:
    return _contact_id.get()


def get_conversation_id() -> str | None:
    return _conversation_id.get()


def clear_turn_context() -> None:
    _contact_id.set(None)
    _conversation_id.set(None)
