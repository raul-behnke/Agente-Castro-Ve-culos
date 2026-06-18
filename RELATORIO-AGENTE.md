# RELATÓRIO TÉCNICO — AGENTE LEONARDO (CASTRO VEÍCULOS)

> Análise para integração ao Dashboard Centralizado de Performance de Agentes — ZOI.
> Base: código-fonte do repositório `leonardo-castro` (clone exato da VPS, HEAD `d6bb0c4`).
> Data: 2026-06-17.

---

## 1. IDENTIFICAÇÃO DO PROJETO

- **Nome do Projeto:** ZOI Agent — Castro Veículos (pacote `zoi-agent`)
- **Cliente:** Castro Veículos (revenda de seminovos, Taubaté/SP)
- **Versão:** `0.1.0` (`pyproject.toml`, `FastAPI(title=..., version="0.1.0")`)
- **Ambiente:** Produção — VPS1 `72.60.137.105`, container `castro_app_prod`, domínio `leonardo-castro.appzoi.com.br`
- **Repositório:** `https://github.com/raul-behnke/leonardo-castro.git` (path VPS `/opt/leonardo-castro`)
- **Responsável Técnico:** NÃO IDENTIFICADO no código. Autor git: Raul Behnke. Marca interna do produto: ZOI.

**Resumo Executivo:**
Agente WhatsApp "Leonardo" de pré-vendas para revenda de seminovos. Roda sobre GoHighLevel (GHL) + WhatsApp Plugin. Recebe webhook de mensagem inbound, busca histórico via API GHL, roda pipeline de 2 LLMs (updater estrutura estado → responder gera as bolhas de texto), dispara ferramentas (estoque, FAQ, fotos, calendário, handoff) e responde no WhatsApp. Qualifica lead por 10 campos de funil; ao concluir, cria nota consolidada no contato + dispara workflow GHL + remove tag-gate. Persistência mínima: **uma única tabela Postgres** com o estado da sessão em JSONB. Telemetria via Prometheus (`/metrics`) + dashboard Grafana. **Nenhuma captura de tokens nem cálculo de custo OpenAI.** Histórico de conversa **não é espelhado localmente** — vive no GHL.

---

## 2. STACK TECNOLÓGICA

- **Backend:** Python ≥3.11, FastAPI ≥0.115, Uvicorn (ASGI async)
- **Frontend:** NÃO IDENTIFICADO (sem frontend — serviço headless; única UI é o Grafana)
- **Banco de Dados:** PostgreSQL 16 (`postgres:16-alpine`)
- **ORM:** SQLAlchemy 2.0 (async, driver `asyncpg`); modelos `DeclarativeBase`
- **Framework de IA:** Nenhum framework de agente. Orquestração própria (`orchestrator.py`) + SDK OpenAI direto. (Histórico: fork de base "ZOI Agno", mas Agno não está nas deps.)
- **LLM Provider:** OpenAI (`openai>=1.54`, `AsyncOpenAI`)
- **Modelos Utilizados:**
  - Updater: `gpt-4o`
  - Responder: `gpt-4o`
  - Extrator de inventário (mini-LLM de filtros): `gpt-4o-mini`
  - Transcrição de áudio: `whisper-1`
- **Serviços Externos:** GoHighLevel / LeadConnector API (`services.leadconnectorhq.com`, v`2021-07-28`), OpenAI API
- **Infraestrutura:** Docker Compose (`compose.prod.yml`) — 2 serviços: `app` + `postgres`. Nginx host-level faz TLS + proxy_pass → `127.0.0.1:8001`.
- **Hospedagem:** VPS própria (Hostinger-class), IP `72.60.137.105`
- **Filas:** NÃO HÁ fila/broker. Concorrência via `asyncio.Task` por `contactId` (tabela em memória `_TASKS`, preempção/cancelamento).
- **Cache:** Cache em memória de processo (`cache.py`) com TTL 5min para estoque e FAQ. Sem Redis.
- **Storage:** Sem object storage. Fotos servidas por URL do GHL. Áudio transcrito é efêmero (nunca persistido).

---

## 3. ARQUITETURA GERAL

**Fluxo completo de atendimento (turno inbound):**

1. **Entrada:** GHL dispara `POST /webhook/inbound?secret=` ao receber mensagem. Payload só traz `contact_id` confiável.
2. **Gate de segurança:** valida `?secret=` (HMAC compare). Valida tag `agente-ia` no contato — sem tag → `200` noop.
3. **Fetch:** `search_conversations(contact_id)` → `conv_id`; `get_messages(conv_id, limit=100)` → histórico completo (sem espelho local).
4. **Normalização:** extrai a rajada de inbounds desde o último outbound; strip de `Received on 📱[...]` e marcadores; concatena. Áudio → Whisper. Imagem/doc sem texto → noop.
5. **Processamento (pipeline 2-LLM):**
   - **Updater** (`gpt-4o`, structured output → `StateUpdate`): extrai campos coletados, intenção, sentimento, flags de handoff, slot escolhido.
   - `merge_into_state` + planner determinístico decide próxima pergunta do funil.
   - **Dispatch de tools** conforme intenção secundária: estoque (`search_inventory`/`get_vehicle_details`), FAQ, fotos, slots de calendário, busca por veículo de origem.
   - **Responder** (`gpt-4o`): gera até 3 bolhas; última bolha = próxima pergunta do funil.
6. **Booking (opcional):** se lead aceitou slot → `book_appointment` antes do responder.
7. **Resposta:** envia fotos em paralelo (`asyncio.gather`) + bolhas sequenciais com sleep 0.6–1.2s, tudo sob `asyncio.shield` (não cancelável por preempção).
8. **Persistência:** salva `SessionState` (JSONB) na tabela `sessions`. Se `terminal_reason` setado → marca sessão fechada + dispara handoff (nota + workflow + remove tag).
9. **Métricas:** incrementa contadores Prometheus.

**Diagrama textual:**

```
WhatsApp (lead)
   ↓
GHL (recebe msg) ──dispara──> POST /webhook/inbound?secret=
   ↓
FastAPI (gate: secret + tag agente-ia)
   ↓
GHL API  ← search_conversations / get_messages(limit=100)   [histórico mora aqui]
   ↓
Whisper (se áudio)
   ↓
Orchestrator (Task por contactId, preempção)
   ↓
Updater LLM (gpt-4o) → StateUpdate
   ↓
Tools (inventory / faq / photos / calendar / origem)
   ↓
Responder LLM (gpt-4o) → bubbles[]
   ↓
GHL API (POST /conversations/messages) → WhatsApp (lead)
   ↓
Postgres (tabela `sessions`, JSONB)   [só estado; sem mensagens, sem tokens]
   ↓ (ao concluir)
GHL CRM (nota consolidada + workflow + remove tag)
   ↓
Prometheus /metrics → Grafana
```

---

## 4. BANCO DE DADOS

- **Tipo:** PostgreSQL 16 (`asyncpg`, async)
- **Host:** Em produção, serviço interno do compose `postgres:5432`, DB `castro_agent`, user `castro` (sem porta exposta no host). Default de dev: `localhost:5432/zoi_agent`.
- **Quantidade de tabelas:** **1** (uma). Schema criado em runtime via `Base.metadata.create_all` (sem migrations/Alembic).

**Tabelas encontradas:**

### Tabela: `sessions`
- **Finalidade:** Persistir o estado da conversa por contato (máquina de estados do funil). Único registro mutável por lead.
- **Campos principais:**
  - `contact_id` `VARCHAR(64)` — **PK** (= contactId do GHL)
  - `state` `JSONB` — `SessionState` serializado (stage, greeted, collected{10 campos}, veiculo_origem, vehicles_shown, last_asked_fields, last_card_external_id, humano_solicitado_count, ai_identity_asked_count, last_sentiment, last_intent, terminal_reason, appointment, created_at, updated_at)
  - `terminal_reason` `VARCHAR(64)` nullable — desfecho (espelhado fora do JSON para filtro rápido)
  - `created_at` / `updated_at` `TIMESTAMPTZ` (server default + onupdate)
- **Relacionamentos:** Nenhum. Tabela isolada, sem FKs.

**Mapa de armazenamento por domínio:**

| Domínio | Onde está | Observação |
|---|---|---|
| Conversas | ❌ não no DB | Só no GHL (`/conversations`) |
| Mensagens | ❌ não no DB | Só no GHL; buscadas a cada turno, não espelhadas |
| Leads / Contatos | ❌ não no DB local | Fonte de verdade = GHL contacts |
| Atendimentos | 🟡 parcial | `sessions.state` (estado atual) + `sessions.terminal_reason` (desfecho). Sem histórico de turnos. |
| Agendamentos | 🟡 parcial | `sessions.state.appointment` (último); criado de fato no calendário GHL |
| Logs | ❌ não no DB | stdout JSON (structlog) — efêmero, sem persistência |
| Tokens | ❌ **não armazenados** | — |
| Custos | ❌ **não calculados** | — |

---

## 5. CONVERSAS E ATENDIMENTOS

**Como uma conversa é criada:** Não há objeto "conversa" local. A conversa existe no GHL. Localmente, o registro de atendimento (`sessions`) nasce em:
- `POST /sessions/{contactId}/greet` (saudação idempotente), ou
- primeiro `POST /webhook/inbound` (via `load_or_new` → `SessionState()` default).

**Como uma conversa é encerrada:** Quando `state.terminal_reason` é setado (`stage="fechado"`). A partir daí, novos inbounds são ignorados (`turn_skipped_terminal`). Encerramentos: handoff (4 razões) ou `abandonado` (via `POST /sessions/{contactId}/abandon`).

**Campos utilizados:**
- `conversationId`: 🟡 existe em runtime (`conv_id`, derivado do GHL a cada turno) — **NÃO persistido** no DB.
- `contactId`: ✅ PK da tabela `sessions`; presente em todo log.
- `locationId`: ✅ fixo por configuração (`GHL_LOCATION_ID`), single-tenant. Não por-conversa.
- `opportunityId`: ❌ **NÃO IDENTIFICADO** — o agente não lê nem grava oportunidades/pipeline.

**Critérios por situação:**

| Situação | Como identificar |
|---|---|
| Atendimento iniciado | Linha de log `webhook_dispatch` / `greet_sent`; criação de row em `sessions`. Métrica `zoi_turns_total`. |
| Atendimento concluído | `state.terminal_reason in {qualificado_agendado, qualificado_sem_agenda, handoff_solicitado, handoff_erro, abandonado}`; `stage="fechado"`. |
| Handoff | `terminal_reason` ∈ {`handoff_solicitado`, `handoff_erro`}; métrica `zoi_handoff_total{reason}`; nota `[ZOI] Qualificação` + workflow GHL + remoção da tag `agente-ia`. |
| Agendamento | `state.appointment` preenchido; `terminal_reason=qualificado_agendado`; appointment criado no calendário GHL (`POST /calendars/events/appointments`). Métrica `zoi_qualificados_total{com_agenda="sim"}`. |
| Follow-up | ❌ **NÃO IDENTIFICADO** no código do agente. (Provavelmente tratado por workflow no GHL, fora deste repo.) |
| Encerramento | `terminal_reason` setado + log `turn_terminal` / `abandon_closed`. |

---

## 6. INTEGRAÇÃO COM GHL / CRM

- **Integração utilizada:** GoHighLevel / LeadConnector REST API (`services.leadconnectorhq.com`), versão `2021-07-28`. Cliente httpx async com retry tenacity (3x em 408/429/5xx).
- **OAuth ou API Key:** **PIT token** (Private Integration Token, single-tenant) via header `Authorization: Bearer <pit>`. Não usa OAuth.

**Endpoints utilizados (encontrados no código):**

| Operação | Método + Path | Arquivo |
|---|---|---|
| Buscar conversas | `GET /conversations/search?locationId&contactId` | `ghl/conversations.py` |
| Buscar mensagens | `GET /conversations/{id}/messages?limit=100` | `ghl/conversations.py` |
| Enviar mensagem | `POST /conversations/messages` (type SMS + attachments) | `ghl/conversations.py` |
| Buscar contato | `GET /contacts/{id}` | `ghl/contacts.py` |
| Atualizar contato | `PUT /contacts/{id}` (inclui customFields) | `ghl/contacts.py` |
| Add nota | `POST /contacts/{id}/notes` | `ghl/contacts.py` |
| Add tag | `POST /contacts/{id}/tags` | `ghl/contacts.py` |
| Remover tag | `DELETE /contacts/{id}/tags` | `ghl/contacts.py` |
| Add ao workflow | `POST /contacts/{id}/workflow/{workflowId}` | `ghl/workflows.py` |
| Ler Custom Value | `GET /locations/{loc}/customValues/{id}` | `ghl/custom_values.py` |
| Free-slots calendário | `GET /calendars/{id}/free-slots` | `tools/calendar.py` |
| Criar agendamento | `POST /calendars/events/appointments` | `tools/calendar.py` |

**Chamadas por área:**

| Área | Existe? | Detalhe |
|---|---|---|
| Contatos | ✅ | get/update, custom fields, notas |
| Conversas | ✅ | search/get messages/send |
| Oportunidades | ❌ | NÃO IDENTIFICADO |
| Calendários | ✅ | free-slots + appointments |
| Pipelines | ❌ | NÃO IDENTIFICADO |
| Custom Fields | ✅ | `veiculo_interesse`, `saudacao_prevendas` (leitura/escrita) |
| Custom Values | ✅ | estoque (JSON) + FAQ (YAML) |
| Tags | ✅ | gate `agente-ia` (add/remove/check) |
| Workflows | ✅ | handoff workflow (1 ID configurado) |

**Dados enviados/recebidos:**
- **Recebe:** histórico de mensagens, dados do contato (tags, custom fields), JSON do estoque (~36 veículos), YAML de FAQ, slots livres.
- **Envia:** mensagens de texto + fotos (WhatsApp via SMS type), atualização de custom field `saudacao_prevendas=SIM`, nota consolidada de qualificação, inscrição em workflow, criação de appointment.

---

## 7. TOKENS E CUSTOS OPENAI

**Os tokens são armazenados?** **NÃO.**

O wrapper LLM (`llm.py`) chama `client.beta.chat.completions.parse` e `client.chat.completions.create`, mas **lê apenas `.choices[0].message`** — o objeto `response.usage` (que contém `prompt_tokens`, `completion_tokens`, `total_tokens`) é **descartado**. Idem para Whisper.

- **Onde:** N/A
- **Tabela:** N/A (não existe coluna/tabela de tokens)
- **Campos:** N/A

**Identificação de campos de token:**
- `input_tokens`: ❌ não capturado
- `output_tokens`: ❌ não capturado
- `total_tokens`: ❌ não capturado

**Modelo utilizado:** `gpt-4o` (updater + responder), `gpt-4o-mini` (extrator inventário), `whisper-1` (áudio). Configurável por env.

**Preço configurado:** ❌ **NÃO IDENTIFICADO.** Nenhuma tabela de preços no código/config.

**Existe cálculo de custo?** **NÃO.**
- **Fórmula encontrada:** Nenhuma. Não há `(input_tokens × preço_input) + (output_tokens × preço_output)` nem qualquer derivação de custo.

A única telemetria de LLM é **latência** (`zoi_llm_latency_seconds`, histograma por componente) — não consumo nem custo.

---

## 8. LOGS E TELEMETRIA

- **Logs existentes:** Logs estruturados JSON (structlog) em stdout. Eventos nomeados: `webhook_dispatch`, `turn_terminal`, `turn_preempted`, `calendar_booked`, `terminal_action_done`, `*_failed`, etc.
- **Sistema de logs:** `structlog` → stdout (JSON quando `LOG_FORMAT=json`). Captura pelo Docker (`docker logs`).
- **Arquivos:** Sem arquivo de log da aplicação. Nginx grava `leonardo-castro.access.log` / `.error.log` (proxy, não conteúdo do agente).
- **Tabelas:** Nenhuma tabela de log.
- **Ferramentas externas:** Prometheus (`/metrics`) + Grafana (`grafana/dashboard.json`). Sem APM/tracing distribuído, sem Sentry, sem Loki configurado no repo.

**Métricas Prometheus expostas:**
- `zoi_turns_total{stage,intent}` — Counter
- `zoi_handoff_total{reason}` — Counter
- `zoi_qualificados_total{com_agenda}` — Counter
- `zoi_llm_latency_seconds{component}` — Histogram (latência, não tokens)
- `zoi_ghl_request_latency_seconds{operation}` — Histogram

**Respostas:**

| Pergunta | Resposta | Localização / Estrutura / Campos |
|---|---|---|
| Histórico de mensagens? | 🟡 SIM, mas **no GHL** (não local) | GHL `/conversations/{id}/messages`; campos `direction`, `body`, `dateAdded`, `attachments`. Não persistido localmente. |
| Histórico de execução? | 🟡 Parcial | Logs stdout efêmeros (structlog) + métricas agregadas Prometheus. Sem trilha por-turno durável. |
| Histórico de erros? | 🟡 Parcial | Logs `*_failed`/`*_error` em stdout + `zoi_handoff_total{reason="handoff_erro"}`. Sem tabela de erros. |
| Histórico de chamadas OpenAI? | 🟡 Só latência | `zoi_llm_latency_seconds` (histograma). Sem tokens, custo, prompt/response, contagem por modelo. |

---

## 9. MÉTRICAS POSSÍVEIS (sem alterar o código)

### Operacionais

| Métrica | Disponível | Fonte | Confiabilidade |
|---|---|---|---|
| Conversas iniciadas | 🟡 Aproximada | Prometheus `zoi_turns_total` (turnos, não conversas únicas) | Média |
| Conversas concluídas | ✅ SIM | `zoi_handoff_total` + `zoi_qualificados_total`; DB `sessions.terminal_reason` | Alta |
| Handoffs | ✅ SIM | `zoi_handoff_total{reason}` | Alta |
| Follow-ups | ❌ NÃO | NÃO IDENTIFICADO no agente | — |
| Agendamentos | ✅ SIM | `zoi_qualificados_total{com_agenda="sim"}`; DB `sessions.state.appointment`; calendário GHL | Alta |
| Abandono | ✅ SIM | DB `sessions.terminal_reason="abandonado"` | Alta |

### Financeiras

| Métrica | Disponível | Fonte | Confiabilidade |
|---|---|---|---|
| Tokens | ❌ NÃO | Não capturados | — |
| Custos OpenAI | ❌ NÃO | Não calculados | — |
| Custo por conversa | ❌ NÃO | — | — |
| Custo por mensagem | ❌ NÃO | — | — |

> Possível apenas estimativa indireta externa (nº de turnos × custo médio assumido), de baixa confiabilidade.

### Comerciais

| Métrica | Disponível | Fonte | Confiabilidade |
|---|---|---|---|
| Oportunidades criadas | ❌ NÃO | Agente não toca em opportunities | — |
| Oportunidades atualizadas | ❌ NÃO | — | — |
| Vendas atribuíveis à IA | 🟡 Indireta | Via GHL fora do repo (workflow/pipeline pós-handoff) | Baixa |
| Leads qualificados | ✅ SIM | `zoi_qualificados_total`; `sessions.terminal_reason` | Alta |

---

## 10. GAPS PARA O DASHBOARD DE PERFORMANCE

| # | GAP | Impacto | Criticidade |
|---|---|---|---|
| 1 | Tokens não armazenados (`usage` descartado) | Impossível medir consumo/custo OpenAI | **Alta** |
| 2 | Custos não calculados (sem tabela de preços nem fórmula) | Sem visão financeira por conversa/mensagem/lead | **Alta** |
| 3 | Sem persistência de mensagens/turnos no DB | Sem histórico durável; depende de chamar GHL; sem auditoria pós-fechamento | **Alta** |
| 4 | `conversationId` não persistido no DB | Dificulta join entre sessão local e conversa GHL no dashboard | Média |
| 5 | Logs apenas em stdout (efêmeros) | Sem trilha de execução/erros consultável historicamente | Média |
| 6 | Sem `opportunityId` / pipeline | Sem atribuição comercial direta (vendas → IA) | **Alta** |
| 7 | Sem histórico de handoff durável (só Counter agregado) | Não dá pra listar/auditar handoffs individuais | Média |
| 8 | Métricas Prometheus são agregadas/efêmeras (retenção curta) | Sem fato granular por lead para BI | Média |
| 9 | Sem evento de follow-up | Métrica de follow-up impossível | Baixa |
| 10 | "Conversas iniciadas" só por turnos (sem unique session counter) | Contagem aproximada | Baixa |

---

## 11. RECOMENDAÇÕES DE INSTRUMENTAÇÃO

Eventos a emitir/persistir (tabela de eventos append-only + captura de `usage`):

| Evento | Motivo | Dados necessários | Complexidade |
|---|---|---|---|
| `AGENT_STARTED` | Marcar início real de atendimento (sessão única) | contactId, conversationId, ts, origem | Baixa |
| `MESSAGE_RECEIVED` | Contar/auditar inbound + base p/ custo | contactId, convId, texto, tipo (texto/áudio), ts | Baixa |
| `MESSAGE_SENT` | Contar outbound + bolhas | contactId, convId, nº bolhas, ts | Baixa |
| `LLM_CALL` | **Habilitar custo** — capturar `response.usage` | model, component, input_tokens, output_tokens, total_tokens, latência, ts | **Média** (ler `usage` já disponível no SDK) |
| `HANDOFF_CREATED` | Auditar handoff individual | contactId, reason, handoff_reason, ts | Baixa |
| `APPOINTMENT_CREATED` | Métrica comercial confiável | contactId, appointmentId, slot, modelo, ts | Baixa |
| `FOLLOWUP_STARTED` / `FOLLOWUP_FINISHED` | Inexistente hoje | contactId, motivo, ts | Média (feature nova) |
| `CONVERSATION_CLOSED` | Desfecho durável (não só Counter) | contactId, terminal_reason, dados coletados, ts | Baixa |
| `OPPORTUNITY_LINKED` | Atribuição de venda à IA | contactId, opportunityId, valor, pipeline stage | Média (depende de integração GHL opportunities) |

**Quick win:** capturar `response.usage` em `llm.py` + tabela `llm_events(contact_id, model, component, input_tokens, output_tokens, total_tokens, latency, created_at)` + tabela estática de preços. Destrava GAPs 1 e 2 com baixo esforço.

---

## 12. SCORE DE OBSERVABILIDADE (0–10)

| Dimensão | Nota | Justificativa |
|---|---|---|
| Banco de Dados | 3 | 1 tabela só (estado atual); sem histórico de mensagens/turnos/eventos. |
| Logs | 5 | structlog JSON bom, mas só stdout, efêmero, sem agregador durável. |
| Custos | 0 | Tokens descartados; zero cálculo de custo. |
| CRM | 8 | Integração GHL ampla e sólida (contatos, conversas, calendário, tags, workflows, notas). |
| Conversas | 6 | Existem no GHL, recuperáveis por API, mas não espelhadas/auditáveis localmente. |
| Telemetria | 6 | Prometheus + Grafana operacionais (latência, turnos, handoffs, qualificados), porém sem custo nem granularidade por lead. |
| Monitoramento | 5 | `/health` + healthchecks Docker + métricas; sem alerting/APM/Sentry. |

**Nota Final: 4,7 / 10**

**Justificativa:** Forte no eixo operacional/CRM (GHL bem integrado, métricas de funil úteis), mas **cego no eixo financeiro** (custo OpenAI inexistente) e **fraco em persistência/auditoria** (estado atual, não histórico). Pronto para um dashboard operacional; não pronto para dashboard de custo ou BI granular.

---

## 13. RESUMO EXECUTIVO FINAL

O agente "Leonardo" é um SDR de WhatsApp para a Castro Veículos sobre GHL. A cada mensagem inbound (webhook tag-gated), busca o histórico no GHL, roda um pipeline de 2 LLMs (`gpt-4o` updater + responder), aciona ferramentas de estoque/FAQ/fotos/calendário e responde em até 3 bolhas. Qualifica o lead por 10 campos; ao concluir, agenda visita ou faz handoff, gravando nota consolidada + workflow no CRM. Persiste **apenas o estado da sessão** (1 tabela Postgres JSONB).

**Já pode ser medido (alta confiança):** leads qualificados, agendamentos, handoffs (por razão), abandonos, distribuição de stage/intent, latência de LLM e de chamadas GHL — tudo via Prometheus/Grafana e via `sessions.terminal_reason`.

**Não pode ser medido:** tokens e custo OpenAI (objeto `usage` descartado), custo por conversa/mensagem, histórico durável de mensagens/turnos (vive só no GHL), oportunidades/vendas atribuíveis (agente não toca em pipeline), follow-ups (inexistentes).

**Principais riscos:** cegueira de custo (sem teto/alerta de gasto OpenAI); ausência de auditoria durável (estado é sobrescrito, não versionado); dependência total da API GHL para qualquer reconstrução de conversa; métricas Prometheus de retenção curta, inadequadas para BI histórico.

**Principais oportunidades:** capturar `usage` já disponível no SDK (quick win → custo); adicionar tabela de eventos append-only (turnos, LLM calls, handoffs, agendamentos) → destrava dashboard financeiro + comercial; persistir `conversationId` para join; integrar opportunities para atribuição de venda.

**Esforço estimado para integração ao Dashboard de Performance:**
- Operacional (consumir Prometheus + ler `sessions`): **baixo** — dias.
- Financeiro (tokens + custo): **médio** — instrumentar `llm.py` + tabela de eventos + preços (~1 sprint).
- Comercial pleno (atribuição de venda): **médio-alto** — depende de integração GHL opportunities.

**Classificação Final: 🟡 Requer Ajustes**
(Pronto para dashboard operacional; requer instrumentação de tokens/custo e camada de eventos persistidos para dashboard financeiro/comercial completo.)
