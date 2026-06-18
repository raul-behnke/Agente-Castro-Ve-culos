# RELATÓRIO DE ADEQUAÇÃO — AGENTE LEONARDO (CASTRO VEÍCULOS)

> Entrega da instrumentação para integração ao Dashboard Centralizado de Performance
> de Agentes (ZOI). Baseado nos GAPs do `RELATORIO-AGENTE.md`.
> Data: 2026-06-17 · Escopo aprovado: **tudo do relatório** · DB: `create_all` additivo.
> **Rodada v2 (correção):** alinhada ao `CONTRATO_EVENTOS_CANONICO.md` (v1) + addendum
> de frota do `PLANO_ADEQUACAO_TELEMETRIA_CASTRO.md`. Ver §0 — Correções v2.

---

## 0. CORREÇÕES v2 (alinhamento ao contrato canônico)

A v1 seguiu os GAPs do relatório antigo e divergiu do CONTRATO CANÔNICO. Esta rodada
corrige sem regredir o que já estava certo (captura de `usage`, tabelas, contextvars,
métricas, dashboard).

### 0.1 Vocabulário de eventos → canônico (`telemetry/events.py`, emissores)
| Antes (v1) | Agora (canônico) | Emissor |
|---|---|---|
| `AGENT_STARTED` | `CONVERSATION_STARTED` | `orchestrator.py` |
| `CONVERSATION_CLOSED` | `CONVERSATION_COMPLETED` | `orchestrator.py` |
| `OPPORTUNITY_LINKED` | `OPPORTUNITY_UPDATED` (observa opp existente) | `tools/handoff.py` |
| — (novo) | `CONVERSATION_ABANDONED` | `endpoints/abandon.py` |
| — (novo) | `LLM_CALL` / `WHISPER_TRANSCRIPTION` (eco do `llm_calls`) | `telemetry/events.py` |
Mantidos já-canônicos: `MESSAGE_RECEIVED`, `MESSAGE_SENT`, `HANDOFF_CREATED`,
`APPOINTMENT_CREATED`, `FOLLOWUP_STARTED`, `FOLLOWUP_FINISHED`. Payloads alinhados ao §3
(ex: `MESSAGE_RECEIVED{kind,chars}`, `MESSAGE_SENT{n_bubbles,chars}`,
`CONVERSATION_COMPLETED{terminal_reason,com_agenda}`, `HANDOFF_CREATED{reason,workflow_id}`,
`OPPORTUNITY_UPDATED{opportunity_id,pipeline_id,stage_id,value_brl,status}`).

### 0.2 Envelope canônico na tabela `events` (`db/models.py`, `telemetry/events.py`)
Adicionados (CONTRATO §2): `event_id` UUID **unique not null** (idempotência — Hub
deduplica), `schema_version=1`, `client="castro"`, `agent="leonardo-castro"`,
`occurred_at` (UTC). `client`/`agent` configuráveis (`TELEMETRY_CLIENT`/`TELEMETRY_AGENT`).

### 0.3 Custo duplo em BRL (`telemetry/pricing.py`, `db/models.py`, `config.py`)
`pricing.py` agora retorna `Cost{cost_usd, cost_brl, usd_brl_rate, pricing_version}`.
`USD_BRL_RATE` (default 5.40) e `PRICING_VERSION` configuráveis. `llm_calls` ganhou
`cost_brl`, `usd_brl_rate`, `pricing_version`, `reasoning_tokens`, `audio_seconds`,
`event_id`. Métrica nova `zoi_llm_cost_brl_total`. Payload de `LLM_CALL`/`WHISPER`
inclui ambos os custos + tokens crus (Hub reconcilia).

### 0.4 Whisper com custo real (`audio/whisper.py`)
`response_format="verbose_json"` → lê `duration` (segundos) → `cost_for_audio_seconds`
(`ceil(seg/60) × preço/min`, USD+BRL) → grava em `llm_calls` (`audio_seconds`,
`component="voice"`) e emite `WHISPER_TRANSCRIPTION`. Antes: tokens=0, custo cego.

### 0.5 Validação
Testes novos (`tests/test_pricing.py`, `tests/test_telemetry.py`) provam, via fake
session factory (sem Postgres): `event_id` UUID único + `client`/`agent`/`schema_version`/
`occurred_at` no envelope; `cost_brl > 0` em `llm_calls`; Whisper com `audio_seconds=90`
→ `2 min × 0.006` USD e BRL convertido; ausência de `AGENT_STARTED`/`CONVERSATION_CLOSED`/
`OPPORTUNITY_LINKED`. **19 testes** de telemetria/pricing passam. Suite total: **164 passam**;
os mesmos **16 fails pré-existentes** inalterados (zero regressão nova).

---

## 1. RESUMO

Implementada a camada de telemetria e custos que faltava no agente. O objeto
`response.usage` da OpenAI — antes **descartado** — passa a ser capturado, precificado
e persistido. Criada trilha durável de eventos de atendimento (operacional/comercial)
e exposição de métricas financeiras no Prometheus/Grafana.

- **Arquivos novos:** 8 (510 LOC) — 4 telemetria, 1 GHL opportunities, 1 endpoint follow-up, 2 testes.
- **Arquivos alterados:** 9 — `llm.py`, `whisper.py`, `db/models.py`, `metrics.py`, `config.py`, `orchestrator.py`, `inbound.py`, `handoff.py`, `schemas.py`, `main.py`, env examples, grafana.
- **Tabelas novas:** 2 — `llm_calls`, `events`.
- **Sem nova dependência.** Schema additivo via `Base.metadata.create_all` no startup.
- **Testes:** +12 novos (todos passam). Suite: **157 passam**; 16 falhas **pré-existentes** (não introduzidas).

---

## 2. APLICAÇÕES POR GAP

| GAP (relatório) | Criticidade | Status | Aplicação |
|---|---|---|---|
| 1 — Tokens não armazenados | Alta | ✅ Resolvido | Captura de `usage` em `llm.py` + tabela `llm_calls` |
| 2 — Custos não calculados | Alta | ✅ Resolvido | `pricing.py` (tabela preços + fórmula) + coluna `cost_usd` + métrica |
| 3 — Sem persistência de turnos/mensagens | Alta | ✅ Resolvido (preview) | Tabela `events` + eventos MESSAGE_RECEIVED/SENT |
| 4 — `conversationId` não persistido | Média | ✅ Resolvido | `SessionState.conversation_id` + colunas em `llm_calls`/`events` |
| 5 — Logs só em stdout | Média | 🟡 Parcial | Eventos agora duráveis no DB; logs stdout mantidos |
| 6 — Sem opportunity/pipeline | Alta | 🟡 Estrutura pronta | `ghl/opportunities.py` + evento OPPORTUNITY_UPDATED (validar API em prod) |
| 7 — Handoff sem histórico durável | Média | ✅ Resolvido | Evento HANDOFF_CREATED (por lead, além do Counter) |
| 8 — Métricas só agregadas | Média | ✅ Resolvido | Fato granular por lead em `llm_calls`/`events` p/ BI |
| 9 — Sem evento de follow-up | Baixa | ✅ Resolvido | Endpoint `POST /sessions/{cid}/followup` + eventos FOLLOWUP_* |
| 10 — Conversas iniciadas aproximadas | Baixa | ✅ Resolvido | Evento CONVERSATION_STARTED (1×/sessão) |

---

## 3. DETALHE DAS APLICAÇÕES

### 3.1 Captura de tokens + custo
- **`src/zoi_agent/telemetry/pricing.py`** (novo): `ModelPrice` + `cost_for_tokens()` /
  `cost_for_audio_minutes()`. Preços default (gpt-4o, gpt-4o-mini, whisper-1) e override
  via `MODEL_PRICES_JSON`. Match por prefixo de modelo. Desconto de input cacheado.
- **`src/zoi_agent/llm.py`** (alterado): `_extract_usage()` lê `prompt_tokens`,
  `completion_tokens`, `total_tokens`, `prompt_tokens_details.cached_tokens`.
  `_record_usage()` (best-effort) chamado após `parse_structured` e `chat_text`.
  Cobre os 4 componentes: `updater`, `responder`, `inventory.extract_filters`,
  `inventory.select_similar`.
- **`src/zoi_agent/audio/whisper.py`** (alterado): registra chamada whisper
  (tokens=0; custo por minuto pendente de duração do áudio).

### 3.2 Persistência durável
- **`src/zoi_agent/db/models.py`** (alterado): tabelas `llm_calls` (id, contact_id,
  conversation_id, component, model, input/output/total/cached tokens, cost_usd,
  latency_ms, created_at — índices em contact/conv/created) e `events` (id, contact_id,
  conversation_id, event_type, payload JSONB, created_at — índices compostos).
- **`src/zoi_agent/telemetry/events.py`** (novo): `record_llm_call()` e `record_event()`.
  Best-effort (try/except, nunca propaga); respeita `TELEMETRY_PERSIST`; sempre
  incrementa Prometheus.
- **`src/zoi_agent/telemetry/context.py`** (novo): contextvars `contact_id`/
  `conversation_id` — setados no orchestrator, lidos pela telemetria sem alterar
  assinaturas das funções LLM.

### 3.3 Eventos de atendimento
- **`orchestrator.py`**: CONVERSATION_STARTED (1×/sessão via flag `agent_started_emitted`),
  MESSAGE_RECEIVED, MESSAGE_SENT, APPOINTMENT_CREATED, CONVERSATION_COMPLETED.
  Persiste `conversation_id` no estado. `process_turn`/`_run_turn` ganham
  `conversation_id` (opcional — não quebra chamadas existentes).
- **`endpoints/inbound.py`**: repassa `conv_id` ao `process_turn`.
- **`tools/handoff.py`**: HANDOFF_CREATED + OPPORTUNITY_UPDATED (lookup best-effort).
- **`endpoints/followup.py`** (novo): FOLLOWUP_STARTED/FINISHED, secret-protected.
- **`main.py`**: registra `followup_router`.

### 3.4 Comercial
- **`src/zoi_agent/ghl/opportunities.py`** (novo): `search_opportunities()` +
  `find_opportunity_for_contact()` (resumo: id, name, status, stage, pipeline, valor).

### 3.5 Métricas + Dashboard
- **`metrics.py`**: `zoi_llm_tokens_total{model,component,kind}`,
  `zoi_llm_cost_usd_total{model,component}`, `zoi_llm_calls_total{model,component}`,
  `zoi_events_total{event_type}`.
- **`grafana/dashboard.json`**: painéis Custo USD (24h), Custo por modelo, Tokens por
  componente, Custo por conversa fechada, Eventos de atendimento.

### 3.6 Configuração
- **`config.py`**: `telemetry_persist: bool = True`, `model_prices_json: str = ""`.
- **`.env.example`** e **`deploy/.env.prod.example`**: `TELEMETRY_PERSIST`, `MODEL_PRICES_JSON`.

---

## 4. EVENTOS IMPLEMENTADOS

| Evento | Origem | Payload principal |
|---|---|---|
| CONVERSATION_STARTED | orchestrator (1×/sessão) | origem, stage |
| MESSAGE_RECEIVED | orchestrator | text(preview), chars |
| MESSAGE_SENT | orchestrator | bubbles, photos, preview |
| APPOINTMENT_CREATED | orchestrator (pós-booking) | appointment_id, slot_iso, modelo |
| CONVERSATION_COMPLETED | orchestrator (terminal) | terminal_reason, com_agenda, collected |
| CONVERSATION_ABANDONED | endpoints/abandon | motivo, had_session |
| LLM_CALL / WHISPER_TRANSCRIPTION | telemetry (eco de llm_calls) | tokens, cost_usd, cost_brl, audio_seconds |
| HANDOFF_CREATED | handoff | terminal_reason, handoff_reason, flags |
| OPPORTUNITY_UPDATED | handoff (best-effort) | opportunity_id, pipeline_id, stage_id, value_brl, status |
| FOLLOWUP_STARTED / FINISHED | endpoint /followup | payload livre do workflow |

---

## 5. VERIFICAÇÃO

- **Testes novos:** `tests/test_pricing.py` (6) + `tests/test_telemetry.py` (6) → **12 passam**.
  Cobrem: custo gpt-4o/mini, desconto cacheado, match por prefixo, modelo sem preço,
  custo de áudio, extração de `usage`, incremento de métricas e contexto de turno.
- **Suite completa:** **157 passam, 16 falham.**
  As 16 falhas são **pré-existentes no código da VPS** (drift testes×produção:
  `fake_dispatch` sem `preferencia_horario`; expectativa `intent="duvida"` no planner).
  Confirmado idêntico no clone pristino — **zero regressão** introduzida.
- **Import smoke:** app FastAPI importa OK; `grafana/dashboard.json` é JSON válido;
  `ruff` limpo nos arquivos novos.

---

## 6. ATIVAÇÃO EM PRODUÇÃO

1. Adicionar ao `.env.prod`: `TELEMETRY_PERSIST=true` (e `MODEL_PRICES_JSON` se quiser
   sobrescrever preços).
2. Rebuild + restart do container `castro_app_prod` (`docker compose -f deploy/compose.prod.yml up -d --build`).
   No startup, `init_schema` cria `llm_calls` e `events` (additivo, não toca em `sessions`).
3. Importar o `grafana/dashboard.json` atualizado.
4. (Opcional) Apontar o workflow de follow-up do GHL para `POST /sessions/{cid}/followup?secret=`.

---

## 7. PENDÊNCIAS (PRÓXIMA LEVA)

| Item | Motivo |
|---|---|
| Custo whisper real | Precisa duração do áudio (`response_format="verbose_json"`) × `per_minute` |
| Texto íntegro de mensagens | Hoje só preview; definir retenção/LGPD antes de guardar conteúdo completo |
| OPPORTUNITY_CREATED/UPDATED automático | Validar shape real da API GHL de opportunities em produção |
| Alembic | Quando o schema evoluir além de additivo |

---

## 8. SCORE DE OBSERVABILIDADE — ANTES × DEPOIS

| Dimensão | Antes | Depois* |
|---|---|---|
| Banco de Dados | 3 | 7 |
| Logs | 5 | 6 |
| Custos | 0 | 8 |
| CRM | 8 | 8 |
| Conversas | 6 | 7 |
| Telemetria | 6 | 8 |
| Monitoramento | 5 | 6 |
| **Nota Final** | **4,7** | **7,1** |

\* Projetado após ativação em produção (`TELEMETRY_PERSIST=true`). Classificação:
🟡 Requer Ajustes → **🟢 Pronto para Integração** (eixo financeiro destravado;
restam refinamentos de whisper/opportunities).
