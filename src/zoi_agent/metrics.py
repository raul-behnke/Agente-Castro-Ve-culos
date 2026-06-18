from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

TURNS_TOTAL = Counter(
    "zoi_turns_total",
    "Total de turnos processados pelo agente",
    ["stage", "intent"],
)

HANDOFF_TOTAL = Counter(
    "zoi_handoff_total",
    "Total de handoffs disparados",
    ["reason"],
)

QUALIFICADOS_TOTAL = Counter(
    "zoi_qualificados_total",
    "Leads qualificados",
    ["com_agenda"],
)

LLM_LATENCY = Histogram(
    "zoi_llm_latency_seconds",
    "Latência das chamadas LLM",
    ["component"],
    buckets=(0.1, 0.25, 0.5, 1, 2, 4, 8, 16),
)

GHL_REQUEST_LATENCY = Histogram(
    "zoi_ghl_request_latency_seconds",
    "Latência das chamadas GHL",
    ["operation"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 4),
)

LLM_TOKENS_TOTAL = Counter(
    "zoi_llm_tokens_total",
    "Tokens consumidos nas chamadas LLM",
    ["model", "component", "kind"],  # kind: input|output|cached_input
)

LLM_COST_USD_TOTAL = Counter(
    "zoi_llm_cost_usd_total",
    "Custo acumulado das chamadas LLM em USD",
    ["model", "component"],
)

LLM_COST_BRL_TOTAL = Counter(
    "zoi_llm_cost_brl_total",
    "Custo acumulado das chamadas LLM em BRL",
    ["model", "component"],
)

LLM_CALLS_TOTAL = Counter(
    "zoi_llm_calls_total",
    "Total de chamadas LLM",
    ["model", "component"],
)

EVENTS_TOTAL = Counter(
    "zoi_events_total",
    "Eventos de atendimento registrados",
    ["event_type"],
)


def render_metrics() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
