"""Router de EXPORT (drop-in da frota) — GET /export/events para o ZOI Hub.

Expõe os eventos canônicos (tabela `events`) no contrato HTTP pull do Hub, sem
acesso direto ao banco. Auth dedicada (separada do webhook):
    secret = HMAC-SHA256(ZOI_EXPORT_SECRET, str(since))   (aceita o secret cru p/ compat)
401 se `ZOI_EXPORT_SECRET` ausente (nunca aberto). Shape:
    {"events": [...envelope v1...], "next_cursor": <id|null>, "count": n}

Config (.env): ZOI_EXPORT_SECRET=<hex32>, EXPORT_TABLE=events,
EXPORT_DSN=postgresql://castro:castro@postgres:5432/castro_agent (opcional;
default = DATABASE_URL convertida p/ psycopg).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row

router = APIRouter()

_TABLE = os.getenv("EXPORT_TABLE", "events")
_MAX = 5000


def _dsn() -> str:
    dsn = os.getenv("EXPORT_DSN") or os.getenv("DATABASE_URL", "")
    # normaliza p/ driver psycopg (remove +asyncpg/+psycopg do SQLAlchemy)
    return dsn.replace("postgresql+asyncpg", "postgresql").replace("postgresql+psycopg", "postgresql")


def _auth_ok(provided: str | None, since: int) -> bool:
    expected = os.getenv("ZOI_EXPORT_SECRET", "")
    if not expected or not provided:
        return False
    h = hmac.new(expected.encode(), str(since).encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(provided, h) or hmac.compare_digest(provided, expected)


@router.get("/export/events")
def export_events(request: Request, since: int = 0, limit: int = 1000):
    if not _auth_ok(request.query_params.get("secret"), since):
        return JSONResponse(status_code=401, content={"action": "unauthorized"})
    lim = max(1, min(int(limit), _MAX))
    sql = (
        f"SELECT id, event_id, schema_version, event_type, client, agent, "
        f"contact_id, conversation_id, occurred_at, payload "
        f"FROM {_TABLE} WHERE id > %s ORDER BY id ASC LIMIT %s"
    )
    events = []
    next_cursor = None
    with psycopg.connect(_dsn(), row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (int(since), lim))
            for r in cur:
                next_cursor = r["id"]
                payload = r["payload"]
                if isinstance(payload, str):
                    payload = json.loads(payload or "{}")
                events.append(
                    {
                        "event_id": r["event_id"],
                        "schema_version": r.get("schema_version") or 1,
                        "event_type": r["event_type"],
                        "client": r["client"],
                        "agent": r["agent"],
                        "contact_id": r["contact_id"],
                        "conversation_id": r.get("conversation_id"),
                        "occurred_at": (
                            r["occurred_at"].isoformat()
                            if hasattr(r["occurred_at"], "isoformat")
                            else r["occurred_at"]
                        ),
                        "payload": payload or {},
                    }
                )
    return {"events": events, "next_cursor": next_cursor, "count": len(events)}
