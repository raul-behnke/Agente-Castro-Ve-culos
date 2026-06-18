"""GHL Opportunities — leitura best-effort para atribuição comercial.

O agente não cria/edita oportunidades; só as consulta para vincular um lead
qualificado a uma opportunity existente no pipeline (evento OPPORTUNITY_LINKED).
Tolerante a variação de schema da API: nunca levanta pro caller.
"""
from __future__ import annotations

from typing import Any

from zoi_agent.config import settings
from zoi_agent.ghl.client import GHLClient, get_client
from zoi_agent.logging import get_logger

log = get_logger(__name__)


async def search_opportunities(
    contact_id: str, *, client: GHLClient | None = None
) -> dict:
    c = client or get_client()
    return await c.get(
        "/opportunities/search",
        params={"location_id": settings.ghl_location_id, "contact_id": contact_id},
        operation="opportunities.search",
    )


def _first_opportunity(payload: dict) -> dict | None:
    opps = payload.get("opportunities") or payload.get("data") or []
    if isinstance(opps, list) and opps:
        return opps[0]
    return None


async def find_opportunity_for_contact(contact_id: str) -> dict[str, Any] | None:
    """Retorna dados resumidos da 1ª opportunity do contato, ou None."""
    try:
        resp = await search_opportunities(contact_id)
    except Exception as e:
        log.warning("opportunity_search_failed", contact_id=contact_id, err=str(e))
        return None
    opp = _first_opportunity(resp)
    if not opp:
        return None
    return {
        "opportunity_id": opp.get("id"),
        "name": opp.get("name"),
        "status": opp.get("status"),
        "stage_id": opp.get("pipelineStageId") or opp.get("stageId"),
        "pipeline_id": opp.get("pipelineId"),
        "monetary_value": opp.get("monetaryValue") or opp.get("value"),
    }
