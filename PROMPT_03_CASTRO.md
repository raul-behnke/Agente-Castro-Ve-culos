Você é o agente de engenharia responsável pelo repositório `leonardo-castro` (agente "Leonardo", Castro Veículos), em produção na VPS1 (72.60.137.105, container castro_app_prod, leonardo-castro.appzoi.com.br).

CONTEXTO
A ZOI constrói o ZOI Performance Hub. Produza PLANO_ADEQUACAO_TELEMETRIA_CASTRO.md adequando ESTE agente para alimentar o Hub. Apenas o plano.

FATOS CONFIRMADOS (HEAD d6bb0c4)
- Stack: Python ≥3.11 + FastAPI async. Docker Compose (app + postgres) + Nginx host. Repo GitHub: raul-behnke/leonardo-castro.
- Banco: PostgreSQL 16 (asyncpg, SQLAlchemy 2.0). UMA tabela: `sessions` (contact_id PK, state JSONB, terminal_reason, created_at, updated_at). Sem Alembic.
- IA: SEM framework de agente — orquestração própria (orchestrator.py) + SDK OpenAI direto. PARTICULARIDADE: você é o ÚNICO agente da frota SEM Agno. Pipeline 2-LLM: Updater (gpt-4o, structured) + Responder (gpt-4o). Extractor gpt-4o-mini. whisper-1.
- CRM: GHL via PIT token (Version 2021-07-28). Contacts/conversations/calendars/tags/workflows/custom values. SEM Opportunities/Pipeline.
- Logs: structlog JSON em stdout (eventos nomeados: webhook_dispatch, turn_terminal, calendar_booked, etc.). Sem arquivo de app.
- Telemetria: Prometheus /metrics (zoi_turns_total, zoi_handoff_total, zoi_qualificados_total, zoi_llm_latency_seconds, zoi_ghl_request_latency_seconds) + Grafana.

GAPS CRÍTICOS
1. TOKENS DESCARTADOS: llm.py chama parse/create mas lê só .choices[0].message — `response.usage` (prompt/completion/total_tokens) é IGNORADO. Idem Whisper. Foco #1.
2. CUSTO INEXISTENTE: sem tabela de preços, sem fórmula. Whisper não contabilizado.
3. Sem persistência de mensagens/turnos: histórico só no GHL.
4. conversationId existe em runtime (conv_id) mas NÃO persistido.
5. Logs efêmeros (só stdout).
6. Sem Opportunities/Pipeline → comercial cego.
7. Sem histórico durável de handoff (só counter agregado).
8. Métricas Prometheus efêmeras.
9. Follow-up inexistente.

PARTICULARIDADE-CHAVE
- Como você NÃO usa Agno, a captura de tokens é MAIS SIMPLES e direta: o objeto `response.usage` JÁ está disponível em llm.py — basta não descartá-lo. Esse é seu quick win mais barato da frota.
- Pipeline 2-LLM: capturar usage no Updater E no Responder (e no extractor de inventário).

O QUE O PLANO DEVE CONTER

1. SITUAÇÃO ATUAL.

2. GAPS — Operacional / Financeiro / Comercial.

3. ADEQUAÇÕES NECESSÁRIAS — Banco | Logs | Tokens | Custos | Whisper | CRM | Oportunidades.
   - Tokens: capturar response.usage em llm.py (Updater + Responder + extractor); gravar tabela `llm_events` (contact_id, conversation_id, model, component, input/output/total_tokens, latency, created_at).
   - Custos: tabela `pricing` por modelo + Whisper.
   - Banco: tabela de eventos append-only; persistir conversationId.

4. ESTRATÉGIA DE INTEGRAÇÃO — Postgres disponível: coletor do Hub lê tabela de eventos + sessions; manter Prometheus.

5. EVENTOS RECOMENDADOS — mapear ao código:
   CONVERSATION_STARTED, CONVERSATION_COMPLETED, HANDOFF_CREATED, APPOINTMENT_CREATED, FOLLOWUP_STARTED, FOLLOWUP_FINISHED, CONVERSATION_ABANDONED, LLM_CALL, WHISPER_TRANSCRIPTION.
   Você já tem terminal_reason (qualificado_agendado/sem_agenda, handoff_solicitado/erro, abandonado) — mapeie a CONVERSATION_COMPLETED/ABANDONED. Follow-up inexistente.

6. PLANO DE EXECUÇÃO — Fase 1 (usage + pricing + llm_events — barato por não ter Agno), Fase 2 (eventos + conversationId + handoff durável), Fase 3 (Opportunities GHL + follow-up).

7. RESUMO EXECUTIVO.

8. SCORE DE ADERÊNCIA — atual (baseline ~4,7/10) e projetado.

REGRA: cite arquivos reais (llm.py, orchestrator.py, ghl/*). Enfatize a vantagem de não usar Agno na captura. Nada genérico.
