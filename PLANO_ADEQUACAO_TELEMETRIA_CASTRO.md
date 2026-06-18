# PLANO DE ADEQUAÇÃO DE TELEMETRIA — Agente Leonardo (Castro Veículos)

> Objetivo: adequar o agente `leonardo-castro` (produção em VPS1 `72.60.137.105`, container `castro_app_prod`, `leonardo-castro.appzoi.com.br`) para alimentar o **ZOI Performance Hub** com dados operacionais, financeiros e comerciais confiáveis.
> Escopo deste documento: **apenas o plano**. Nenhuma alteração de código aqui.
> Baseline de referência: HEAD `d6bb0c4`.

---

## 1. SITUAÇÃO ATUAL

### 1.1 Stack real
- **Runtime**: Python ≥3.11 + FastAPI async. `src/zoi_agent/main.py` expõe `/webhook/inbound`, `/sessions/{id}/greet`, `/sessions/{id}/abandon`, `/health`, `/metrics`.
- **Deploy**: Docker Compose (`deploy/compose.prod.yml`: serviços `app` + `postgres`) + Nginx host-level com TLS. App escuta `127.0.0.1:8001`. Imagem **buildada** (sem bind-mount) — toda mudança de código exige rebuild.
- **Banco**: PostgreSQL 16 via asyncpg + SQLAlchemy 2.0. **UMA tabela** (`src/zoi_agent/db/models.py` → `sessions`): `contact_id` (PK), `state` JSONB, `terminal_reason`, `created_at`, `updated_at`. Schema criado por `Base.metadata.create_all` em `db/sessions.py::init_schema` — **sem Alembic**.
- **IA**: **único agente da frota SEM Agno**. Orquestração própria (`orchestrator.py`) + SDK OpenAI direto (`llm.py`). Pipeline 2-LLM por turno:
  - **Updater** — `parse_structured` (gpt-4o), `agent/updater.py:219`, `component="updater"`.
  - **Responder** — `chat_text` (gpt-4o), `agent/responder.py:309`, `component="responder"`.
  - **Extractor de inventário** — DUAS chamadas gpt-4o-mini: `tools/inventory.py:237` (`component="inventory.extract_filters"`) e `tools/inventory.py:288` (`component="inventory.select_similar"`).
  - **Whisper** — `audio/whisper.py:47` (`whisper-1`).
- **CRM**: GHL via PIT token (Version `2021-07-28`). Módulos `ghl/`: `contacts.py`, `conversations.py`, `calendars`, `custom_values.py`, `workflows.py`, `tags`. **Sem Opportunities/Pipeline**.
- **Logs**: `structlog` JSON em stdout. Eventos nomeados reais já emitidos: `webhook_dispatch`, `updater_result`, `next_question_planned`, `responder_call`, `responder_result`, `photos_sent`, `turn_terminal`, `turn_preempted`. **Sem arquivo de log — efêmero no stdout do container.**
- **Telemetria**: Prometheus `/metrics` (`metrics.py`): `zoi_turns_total{stage,intent}`, `zoi_handoff_total{reason}`, `zoi_qualificados_total{com_agenda}`, `zoi_llm_latency_seconds{component}`, `zoi_ghl_request_latency_seconds{operation}` + Grafana.

### 1.2 O que JÁ funciona a favor do Hub
- `response.usage` **já existe** nos objetos retornados em `llm.py` (parse/create) — só está sendo descartado.
- `terminal_reason` já é estado de primeira classe (`sessions.terminal_reason` + `turn_terminal`).
- Latência LLM e GHL já instrumentadas via histogram.
- `created_at`/`updated_at` já existem na tabela `sessions`.

---

## 2. GAPS

### 2.1 Operacional
- **G5 — Logs efêmeros**: só stdout do container; reinício/rotação perde tudo. Sem trilha auditável de turnos.
- **G8 — Métricas Prometheus efêmeras**: registry in-process zera a cada restart/rebuild (que é frequente, pois a imagem é buildada). Counters não são fonte histórica.
- **G3 — Sem persistência de mensagens/turnos**: histórico vive só no GHL (`GET /conversations/{id}/messages`). Nenhum espelho local → impossível reprocessar/auditar/treinar.
- **G4 — `conversationId` não persistido**: `conv_id` é resolvido em runtime em `orchestrator.py::_fetch_history` mas não é gravado em `sessions.state` nem em tabela de eventos. Sem chave de junção estável conversa↔turnos.

### 2.2 Financeiro
- **G1 — TOKENS DESCARTADOS (foco #1)**: `llm.py::parse_structured` lê só `resp.choices[0].message.parsed` (linha 47) e `chat_text` lê só `resp.choices[0].message.content` (linha 74). `resp.usage` (`prompt_tokens`/`completion_tokens`/`total_tokens`) é **ignorado** nas 4 chamadas (updater, responder, 2× inventory). Consumo real desconhecido.
- **G2 — CUSTO INEXISTENTE**: sem tabela de preços por modelo, sem fórmula token→R$/US$. Impossível atribuir custo por contato/conversa.
- **Whisper sem contabilização**: `audio/whisper.py` mede só latência (`LLM_LATENCY component="whisper"`, linha 54). `whisper-1` é cobrado por **segundos de áudio**, não tokens — duração não é capturada → custo de transcrição = cego.

### 2.3 Comercial
- **G6 — Sem Opportunities/Pipeline**: GHL usado sem etapa comercial estruturada → funil cego para o comercial; Hub não recebe estágio/valor.
- **G7 — Handoff sem histórico durável**: `tools/handoff.py` só incrementa `HANDOFF_TOTAL` (linha 63) e `QUALIFICADOS_TOTAL` (65/67) — counters agregados e efêmeros. Sem linha por handoff (quem, quando, motivo, contexto).
- **G9 — Follow-up inexistente**: nenhum mecanismo de reengajamento; leads sem resposta morrem silenciosamente.

---

## 3. ADEQUAÇÕES NECESSÁRIAS

### 3.1 Tokens — *quick win mais barato da frota*
> **Vantagem estrutural por NÃO usar Agno**: não há camada de framework abstraindo a resposta do SDK. O objeto `response` cru do OpenAI já está na mão dentro de `llm.py`. Capturar `response.usage` é **uma leitura de atributo** — sem hooks, sem callbacks, sem instrumentar um framework. É o ponto de captura mais simples de toda a frota.

- `parse_structured` e `chat_text` passam a ler `resp.usage` (`prompt_tokens`, `completion_tokens`, `total_tokens`) além do conteúdo.
- Ambas as funções já recebem `component` e `model` — basta propagar para a gravação.
- Receber `contact_id` e `conversation_id` como parâmetros opcionais (hoje não chegam ao `llm.py`) para atribuição. Threading a partir de `orchestrator.py::_run_turn` (que já tem ambos).
- Gravar **1 linha por chamada** em `llm_events`.

### 3.2 Banco — tabela de eventos append-only
- Nova tabela **`llm_events`** (append-only, sem update):
  `id` (PK), `contact_id`, `conversation_id`, `model`, `component` (`updater`/`responder`/`inventory.extract_filters`/`inventory.select_similar`), `input_tokens`, `output_tokens`, `total_tokens`, `latency_ms`, `created_at` (tz-aware, default `func.now()`).
- Nova tabela **`whisper_events`**: `id`, `contact_id`, `conversation_id`, `audio_seconds`, `chars`, `latency_ms`, `created_at`.
- Nova tabela **`agent_events`** (event log de domínio, ver §5): `id`, `contact_id`, `conversation_id`, `event_type`, `payload` JSONB, `created_at`.
- **Persistir `conversationId`**: gravar `conv_id` em `sessions.state.conversation_id` no `_run_turn` (já resolvido em `_fetch_history`) E em cada linha de evento — fecha G4 e dá chave de junção.
- **Migrações**: sem Alembic hoje. Como há tabelas novas append-only e o app usa `create_all`, Fase 1 pode nascer via `create_all` (idempotente). **Recomendado introduzir Alembic na Fase 2** antes que o schema de eventos evolua, para versionar sem `DROP`.

### 3.3 Custos — tabela de preços + fórmula
- Nova tabela **`pricing`**: `model` (PK), `input_per_1k`, `output_per_1k`, `currency`, `effective_from`. Seed inicial: gpt-4o, gpt-4o-mini.
- Whisper: linha de preço **por minuto de áudio** (modelo `whisper-1`), não por token.
- Custo derivado é responsabilidade do **coletor do Hub** (JOIN `llm_events` × `pricing` por `model` + janela `effective_from`) — o agente **não** calcula custo, só grava unidades brutas (tokens, segundos). Mantém o agente barato e o pricing centralizável.

### 3.4 Whisper
- Capturar **duração do áudio** (segundos) em `audio/whisper.py::_transcribe_bytes` — calcular a partir do arquivo baixado/ffprobe ou estimar pelo tamanho/bitrate quando indisponível.
- Gravar `whisper_events`. Manter `LLM_LATENCY component="whisper"` para continuidade do Grafana.

### 3.5 Logs
- Manter `structlog` JSON em stdout (não regredir).
- A trilha durável passa a ser `agent_events` + `llm_events` no Postgres — esta é a fonte para o Hub, **não** o stdout.
- Recomendado: shipping de stdout para destino persistente (Loki/arquivo) como item de infra de Fase 2 (não bloqueante para o Hub).

### 3.6 CRM
- Persistir `conversation_id` (§3.2) para casar com GHL.
- Handoff durável: além dos counters em `handoff.py`, gravar `agent_events(event_type='HANDOFF_CREATED')` com `terminal_reason`, motivo e snapshot de `collected`.

### 3.7 Oportunidades (Fase 3)
- Criar Opportunity no GHL no momento da qualificação (`qualificado_agendado`/`qualificado_sem_agenda`) e espelhar `APPOINTMENT_CREATED`/handoff como eventos. Exige novo módulo `ghl/opportunities.py` (hoje inexistente).

---

## 4. ESTRATÉGIA DE INTEGRAÇÃO COM O HUB

- **Postgres como ponto de coleta**: o Hub lê diretamente as tabelas append-only (`llm_events`, `whisper_events`, `agent_events`) + `sessions`. Sem novo barramento; o banco já está disponível e é o caminho de menor atrito.
- **Modelo pull**: coletor do Hub consulta por `created_at > last_seen` (cursor incremental) — por isso todas as tabelas de evento têm `created_at` indexado e são **append-only** (sem `UPDATE`/`DELETE`, leitura segura sem locks).
- **Prometheus mantido**: `/metrics` e Grafana seguem para observabilidade operacional em tempo real (latência, taxa de turnos). Hub usa Postgres para histórico/financeiro/comercial. As duas camadas coexistem; não se substituem.
- **Junção**: `contact_id` (já PK de `sessions`) + `conversation_id` (a persistir) são as chaves de correlação entre turnos, custo e desfecho.

---

## 5. EVENTOS RECOMENDADOS (mapeados ao código real)

| Evento | Onde emitir | Sinal no código atual |
|---|---|---|
| `CONVERSATION_STARTED` | `endpoints/greet.py` (greet enviado) / 1º turno | `greet_sent`; `state.greeted` |
| `LLM_CALL` | `llm.py` (parse_structured + chat_text) | `resp.usage` (hoje descartado) → `llm_events` |
| `WHISPER_TRANSCRIPTION` | `audio/whisper.py::_transcribe_bytes` | `audio_transcribed` → `whisper_events` |
| `CONVERSATION_COMPLETED` | `orchestrator.py` `turn_terminal` | `terminal_reason ∈ {qualificado_agendado, qualificado_sem_agenda, handoff_solicitado, handoff_erro}` |
| `CONVERSATION_ABANDONED` | `endpoints/abandon.py` | `terminal_reason = abandonado` |
| `HANDOFF_CREATED` | `tools/handoff.py::encaminhar_para_vendedor` | já incrementa `HANDOFF_TOTAL` (linha 63) — adicionar linha durável |
| `APPOINTMENT_CREATED` | `tools/calendar.py` (book) | evento `calendar_booked`; `state.appointment` |
| `FOLLOWUP_STARTED` / `FOLLOWUP_FINISHED` | **inexistente** | criar na Fase 3 |

Mapeamento direto: `terminal_reason` → `CONVERSATION_COMPLETED` (qualificados/handoffs) ou `CONVERSATION_ABANDONED` (abandono). Follow-up é o único grupo que não tem âncora no código hoje.

---

## 6. PLANO DE EXECUÇÃO

### Fase 1 — Captura de consumo (barata; viável por não ter Agno) — *prioridade máxima*
1. `llm.py`: ler `resp.usage` em `parse_structured` e `chat_text`; aceitar `contact_id`/`conversation_id` opcionais.
2. `orchestrator.py`: propagar `contact_id` + `conv_id` às chamadas LLM (Updater, Responder, ambos os extractors de inventário).
3. Tabela `llm_events` + tabela `pricing` (seed gpt-4o / gpt-4o-mini / whisper-1) via `create_all`.
4. `audio/whisper.py`: capturar segundos de áudio → `whisper_events`.
5. Smoke: confirmar 1 linha em `llm_events` por chamada nos 4 componentes + 1 em `whisper_events` por áudio.
**Entrega**: consumo e base de custo 100% capturados. Nenhuma mudança de comportamento do agente.

### Fase 2 — Eventos de domínio + durabilidade
1. Tabela `agent_events` + persistência de `conversation_id` em `sessions.state` e nos eventos.
2. Emitir `CONVERSATION_STARTED/COMPLETED/ABANDONED`, `HANDOFF_CREATED` (handoff durável), `APPOINTMENT_CREATED`.
3. Introduzir **Alembic** para versionar o schema de eventos.
4. (Infra) shipping de stdout para destino persistente.

### Fase 3 — Comercial + reengajamento
1. `ghl/opportunities.py`: criar/atualizar Opportunity no funil GHL na qualificação.
2. Follow-up: scheduler de reengajamento + eventos `FOLLOWUP_STARTED/FINISHED`.

---

## 7. RESUMO EXECUTIVO

O agente Leonardo é o **único da frota sem Agno** — e isso é uma **vantagem** para telemetria de custo: o `response.usage` do SDK OpenAI já está disponível, cru, dentro de `llm.py`; hoje é simplesmente descartado. A Fase 1 (capturar `usage` nas 4 chamadas LLM + duração no Whisper, gravar em `llm_events`/`whisper_events`, seed de `pricing`) é o **quick win mais barato da frota** e fecha os dois gaps financeiros (G1, G2) sem alterar comportamento. As Fases 2 e 3 dão durabilidade (eventos append-only, `conversation_id` persistido, handoff com histórico, Alembic) e visão comercial (Opportunities + follow-up). O Hub integra por **pull no Postgres**, mantendo Prometheus/Grafana para operação em tempo real.

---

## 8. SCORE DE ADERÊNCIA

| Dimensão | Atual | Projetado (pós Fase 1) | Projetado (pós Fase 3) |
|---|---|---|---|
| Captura de tokens | 0/10 | 9/10 | 9/10 |
| Custo (R$/conversa) | 0/10 | 7/10 (tokens+pricing; falta rateio fino) | 9/10 |
| Whisper contabilizado | 0/10 | 8/10 | 9/10 |
| Persistência de turnos/eventos | 1/10 | 4/10 | 9/10 |
| `conversationId` durável | 0/10 | 3/10 | 9/10 |
| Handoff com histórico | 3/10 (counter) | 3/10 | 9/10 |
| Comercial (Opportunities) | 0/10 | 0/10 | 8/10 |
| Follow-up | 0/10 | 0/10 | 8/10 |
| Observabilidade operacional | 7/10 | 7/10 | 8/10 |
| **Média ponderada** | **~4,7/10** *(baseline)* | **~6,2/10** | **~8,7/10** |

> A Fase 1 sozinha move o eixo financeiro de 0 para ~8 com esforço mínimo — consequência direta da ausência de Agno.

---

## ADENDO — Alinhamento de Frota v1 (decisões centrais, sobrepõem o acima)

### A. Contrato canônico de eventos
Consolidar `llm_events` + `whisper_events` + `agent_events` sob o envelope do `CONTRATO_EVENTOS_CANONICO.md` (v1): `event_id`, `schema_version=1`, `event_type`, `client="castro"`, `agent="leonardo-castro"`, `contact_id`, `conversation_id`, `occurred_at` (UTC), `payload`. `component` ∈ vocabulário do contrato (`updater`/`responder`/`inventory_extract`/`inventory_select`).

### B. Custo DUPLO em BRL — **MUDANÇA ao plano original**
O plano original delegava o custo 100% ao Hub (só tokens crus). **Decisão da frota: o agente TAMBÉM calcula custo em BRL.** Ajuste §3.3:
- Adicionar tabela `pricing` LOCAL (`input_per_1k`, `output_per_1k`, `whisper_per_min`, `usd_brl_rate`, `pricing_version`).
- Em cada `LLM_CALL`/`WHISPER`, gravar tokens crus **+** `cost_usd` + `cost_brl` + `usd_brl_rate` + `pricing_version`.
- O Hub continua recalculando `hub_cost_brl` (reconciliação) — agora compara contra o custo do agente, não preenche do zero.
Custo barato aqui (sem Agno), então calcular nos dois lados não acrescenta risco.

### C. Integração — transporte PULL SQL
Confirmado: Hub lê tabelas via Postgres por cursor. Adapter: `postgres_adapter.py` (registry `leonardo-castro`). Expor `agent_events` como fonte primária (ou view consolidando `llm_events`+`agent_events`).

### D. LGPD — adiado para pós-MVP
Sem tratamento de PII no MVP. Dívida técnica pós-MVP.
