"""POST /sessions/{contactId}/followup — registra eventos de follow-up.

O agente não dispara follow-ups por conta própria (isso vive em workflows do
GHL). Este endpoint é o ponto de instrumentação: o workflow chama aqui para
deixar a trilha FOLLOWUP_STARTED / FOLLOWUP_FINISHED auditável no dashboard.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Path, Request

from zoi_agent.logging import get_logger
from zoi_agent.security import require_secret
from zoi_agent.telemetry import events as tel

router = APIRouter()
log = get_logger(__name__)

_EVENT_BY_ACTION: dict[str, str] = {
    "started": tel.FOLLOWUP_STARTED,
    "finished": tel.FOLLOWUP_FINISHED,
}


@router.post("/sessions/{contact_id}/followup", dependencies=[Depends(require_secret)])
async def followup(
    request: Request,
    contact_id: str = Path(..., min_length=1),
    action: Literal["started", "finished"] = "started",
) -> dict:
    try:
        body: dict[str, Any] = await request.json()
    except Exception:
        body = {}
    act = (body.get("action") or action or "started").strip().lower()
    event_type = _EVENT_BY_ACTION.get(act)
    if event_type is None:
        return {"status": "ignored", "reason": f"unknown action {act!r}"}

    payload = {k: v for k, v in body.items() if k != "action"}
    await tel.record_event(event_type, contact_id=contact_id, payload=payload)
    log.info("followup_event", contact_id=contact_id, action=act)
    return {"status": "ok", "event": event_type}
