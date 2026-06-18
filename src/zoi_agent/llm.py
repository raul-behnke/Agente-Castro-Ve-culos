from __future__ import annotations

import time
from typing import Any, TypeVar

from openai import AsyncOpenAI
from pydantic import BaseModel

from zoi_agent.config import settings
from zoi_agent.metrics import LLM_LATENCY

T = TypeVar("T", bound=BaseModel)

_client: AsyncOpenAI | None = None


def get_openai() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(api_key=settings.openai_api_key)
    return _client


def _extract_usage(resp: Any) -> tuple[int, int, int, int]:
    """Retorna (input_tokens, output_tokens, total_tokens, cached_input_tokens).
    Tolerante a ausência de `usage` (zera tudo)."""
    usage = getattr(resp, "usage", None)
    if usage is None:
        return 0, 0, 0, 0
    inp = int(getattr(usage, "prompt_tokens", 0) or 0)
    out = int(getattr(usage, "completion_tokens", 0) or 0)
    total = int(getattr(usage, "total_tokens", 0) or 0) or (inp + out)
    cached = 0
    details = getattr(usage, "prompt_tokens_details", None)
    if details is not None:
        cached = int(getattr(details, "cached_tokens", 0) or 0)
    return inp, out, total, cached


async def _record_usage(*, resp: Any, model: str, component: str, latency_s: float) -> None:
    """Best-effort: nunca propaga exceção pro caller."""
    try:
        inp, out, total, cached = _extract_usage(resp)
        from zoi_agent.telemetry.events import record_llm_call

        await record_llm_call(
            component=component,
            model=model,
            input_tokens=inp,
            output_tokens=out,
            total_tokens=total,
            cached_input_tokens=cached,
            latency_ms=int(latency_s * 1000),
        )
    except Exception:
        # telemetria jamais quebra a chamada LLM
        pass


async def parse_structured(
    *,
    model: str,
    schema: type[T],
    system: str,
    user: str,
    component: str = "llm",
    temperature: float = 0.0,
) -> T:
    client = get_openai()
    start = time.perf_counter()
    try:
        resp = await client.beta.chat.completions.parse(
            model=model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            response_format=schema,
            temperature=temperature,
        )
    finally:
        elapsed = time.perf_counter() - start
        LLM_LATENCY.labels(component=component).observe(elapsed)
    await _record_usage(resp=resp, model=model, component=component, latency_s=elapsed)
    parsed = resp.choices[0].message.parsed
    if parsed is None:
        raise RuntimeError(f"LLM {model} retornou parsed=None (refusal? {resp.choices[0].message.refusal!r})")
    return parsed


async def chat_text(
    *,
    model: str,
    system: str,
    user: str,
    component: str = "llm",
    temperature: float = 0.4,
) -> str:
    client = get_openai()
    start = time.perf_counter()
    try:
        resp = await client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=temperature,
        )
    finally:
        elapsed = time.perf_counter() - start
        LLM_LATENCY.labels(component=component).observe(elapsed)
    await _record_usage(resp=resp, model=model, component=component, latency_s=elapsed)
    return resp.choices[0].message.content or ""
