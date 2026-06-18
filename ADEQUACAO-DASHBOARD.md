# ADEQUAÇÃO — INSTRUMENTAÇÃO PARA DASHBOARD DE PERFORMANCE

> Implementa os GAPs do `RELATORIO-AGENTE.md`. Foco: destravar eixo financeiro
> (tokens/custo) + eventos duráveis (operacional/comercial). Sem nova dependência;
> tabelas criadas no startup via `Base.metadata.create_all` (additivo, idempotente).

## O que mudou

### Custos OpenAI (GAPs 1 e 2)
- `telemetry/pricing.py` — tabela de preços (USD/1M tokens) + `cost_for_tokens` /
  `cost_for_audio_minutes`. Override via env `MODEL_PRICES_JSON`.
- `llm.py` — captura `response.usage` (input/output/total/cached tokens) em
  `parse_structured` e `chat_text`, calcula custo e registra. Antes era descartado.
- `audio/whisper.py` — registra chamada whisper (custo real exige duração do áudio;
  tokens=0 por ora — ver "Pendências").

### Persistência durável (GAPs 3, 4, 7)
- `db/models.py` — 2 tabelas novas:
  - `llm_calls` — 1 linha por chamada LLM (tokens, custo, latência, contact/conversation).
  - `events` — trilha append-only de atendimento (JSONB).
- `telemetry/events.py` — `record_llm_call` / `record_event` (best-effort: nunca
  quebram um turno; respeitam `TELEMETRY_PERSIST`).
- `telemetry/context.py` — contextvars carregam contact_id/conversation_id pelo
  pipeline async sem poluir assinaturas.
- `SessionState.conversation_id` agora é persistido (join sessão ↔ conversa GHL).

### Eventos emitidos (GAP 11) — vocabulário canônico (CONTRATO §3)
`CONVERSATION_STARTED`, `MESSAGE_RECEIVED`, `MESSAGE_SENT`, `APPOINTMENT_CREATED`,
`CONVERSATION_COMPLETED` (orchestrator); `CONVERSATION_ABANDONED` (abandon);
`HANDOFF_CREATED`, `OPPORTUNITY_UPDATED` (handoff); `LLM_CALL`/`WHISPER_TRANSCRIPTION`
(telemetria); `FOLLOWUP_STARTED`/`FOLLOWUP_FINISHED` (endpoint novo).
Todos sob envelope canônico (`event_id`, `schema_version`, `client`, `agent`, `occurred_at`).

### Comercial (GAP 6)
- `ghl/opportunities.py` — leitura best-effort de opportunity do contato; no handoff
  emite `OPPORTUNITY_UPDATED` (opportunity_id, pipeline_id, stage_id, value_brl, status).

### Follow-up (GAP 9)
- `POST /sessions/{contactId}/followup?secret=` — workflow do GHL chama para registrar
  início/fim de follow-up (`{"action":"started"|"finished", ...}`).

### Métricas Prometheus novas
`zoi_llm_tokens_total{model,component,kind}`, `zoi_llm_cost_usd_total{model,component}`,
`zoi_llm_calls_total{model,component}`, `zoi_events_total{event_type}`.
Dashboard Grafana ganhou painéis de custo USD, tokens/componente, custo/conversa e eventos.

## Config nova
```
TELEMETRY_PERSIST=true          # liga persistência em llm_calls/events
MODEL_PRICES_JSON=              # override opcional da tabela de preços
USD_BRL_RATE=5.40              # câmbio p/ custo BRL (contrato §4)
PRICING_VERSION=2026-06-17     # versão da tabela de preços
TELEMETRY_CLIENT=castro        # envelope canônico
TELEMETRY_AGENT=leonardo-castro
```

## Queries SQL para o Dashboard

```sql
-- Custo total BRL/USD por dia
SELECT date_trunc('day', created_at) AS dia,
       round(sum(cost_brl)::numeric, 4) AS brl, round(sum(cost_usd)::numeric, 4) AS usd
FROM llm_calls GROUP BY 1 ORDER BY 1;

-- Custo BRL por conversa
SELECT conversation_id, round(sum(cost_brl)::numeric, 4) AS brl, sum(total_tokens) AS tokens
FROM llm_calls WHERE conversation_id IS NOT NULL GROUP BY 1 ORDER BY brl DESC;

-- Custo por componente/modelo
SELECT component, model, count(*) AS calls, sum(total_tokens) AS tokens,
       round(sum(cost_brl)::numeric, 4) AS brl
FROM llm_calls GROUP BY 1,2 ORDER BY brl DESC;

-- Whisper: custo por minuto de áudio
SELECT count(*) AS transcricoes, round(sum(audio_seconds)/60.0, 1) AS minutos,
       round(sum(cost_brl)::numeric, 4) AS brl
FROM llm_calls WHERE component='voice';

-- Funil de desfechos (24h)
SELECT payload->>'terminal_reason' AS desfecho, count(*)
FROM events WHERE event_type='CONVERSATION_COMPLETED'
  AND created_at > now() - interval '24 hours' GROUP BY 1;

-- Custo médio BRL por conversa concluída
SELECT round(
  (SELECT sum(cost_brl) FROM llm_calls)::numeric
  / NULLIF((SELECT count(*) FROM events WHERE event_type='CONVERSATION_COMPLETED'),0), 4
) AS brl_por_conversa;

-- Eventos para o Hub (pull por cursor; dedup por event_id)
SELECT event_id, schema_version, client, agent, event_type, contact_id,
       conversation_id, payload, occurred_at
FROM events WHERE id > :cursor ORDER BY id LIMIT 500;
```

## Verificação
- `pytest tests/test_pricing.py tests/test_telemetry.py` — 19 passam (v2).
- Suite total: 164 passam. Os 16 testes que falham são **pré-existentes** (drift
  entre testes e código de produção da VPS — `fake_dispatch` sem `preferencia_horario`
  e expectativa de `intent="duvida"` no planner); confirmados idênticos no clone
  pristino, **não** introduzidos por esta adequação.

## Pendências (próxima leva)
- Custo de whisper: ✅ resolvido na v2 (`verbose_json` → `duration` → custo USD+BRL).
- Persistência de corpo de mensagens completa: hoje `MESSAGE_RECEIVED`/`MESSAGE_SENT`
  guardam só `kind`/`chars` (LGPD adiada — addendum D); avaliar texto íntegro depois.
- Migrations: avaliar Alembic quando o schema evoluir além de additivo.
- Disparo automático de `OPPORTUNITY_CREATED/UPDATED` depende do shape real da API GHL
  de opportunities — validar em produção e ajustar `ghl/opportunities.py`.
