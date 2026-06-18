Você é o agente de engenharia do repositório `leonardo-castro` (Leonardo, Castro Veículos).

CONTEXTO — ATENÇÃO
A adequação aplicada (`RELATORIO-ADEQUACAO.md`) seguiu os GAPs do relatório ANTIGO, NÃO o `PLANO_ADEQUACAO_TELEMETRIA_CASTRO.md` (que tem o addendum de frota). Resultado: maior número de desvios do CONTRATO CANÔNICO v1. Esta é a rodada de CORREÇÃO (v2). Referências OBRIGATÓRIAS: `/Users/raulbehnke/var-zoi/CONTRATO_EVENTOS_CANONICO.md` + addendum do `PLANO_ADEQUACAO_TELEMETRIA_CASTRO.md`. Atualize código + `RELATORIO-ADEQUACAO.md`.

O QUE JÁ ESTÁ CERTO (não regredir)
- Captura de `usage` nos 4 componentes (updater/responder/2× inventory), tabelas `llm_calls` + `events`, `conversation_id` persistido, contextvars, métricas Prometheus de custo, dashboard. Manter.

GAPS A CORRIGIR (bloqueiam integração)

1. VOCABULÁRIO de eventos ERRADO. Renomear para o contrato canônico:
   - `AGENT_STARTED` → `CONVERSATION_STARTED`.
   - `CONVERSATION_CLOSED` → `CONVERSATION_COMPLETED`.
   - `OPPORTUNITY_LINKED` → `OPPORTUNITY_CREATED`/`OPPORTUNITY_UPDATED`.
   - Manter `MESSAGE_RECEIVED`/`MESSAGE_SENT`/`HANDOFF_CREATED`/`APPOINTMENT_CREATED`/`FOLLOWUP_STARTED`/`FOLLOWUP_FINISHED` (já canônicos).

2. ENVELOPE CANÔNICO incompleto. A tabela `events` NÃO tem `event_id`, `schema_version`, `client` NEM `agent`. Adicionar TODAS:
   - `event_id` TEXT UNIQUE NOT NULL = `uuid4()` (idempotência — Hub deduplica).
   - `schema_version` INTEGER DEFAULT 1.
   - `client` TEXT = `"castro"`.
   - `agent` TEXT = `"leonardo-castro"`.
   Preencher em `telemetry/events.py::record_event`.

3. CUSTO DUPLO EM BRL (addendum ignorado). Hoje `cost_usd` só. Adicionar:
   - `pricing.py`: `usd_brl_rate` + `pricing_version`; `cost_for_tokens`/`cost_for_audio_minutes` retornam USD e BRL.
   - `llm_calls` ganha `cost_brl`, `usd_brl_rate`, `pricing_version`.
   - Payload de `LLM_CALL`/`WHISPER` inclui ambos os custos.

4. WHISPER SEM CUSTO. Hoje grava tokens=0, duração pendente. Corrigir `audio/whisper.py`: `response_format="verbose_json"` → ler `duration` → `cost_for_audio_minutes` (USD+BRL) → gravar em `llm_calls` + emitir `WHISPER_TRANSCRIPTION`.

ENTREGÁVEL
- Código + testes novos passando (manter as 16 falhas pré-existentes inalteradas; zero regressão nova).
- Atualizar `RELATORIO-ADEQUACAO.md`: seção "Correções v2", mapa de eventos renomeados, envelope canônico, custo BRL, Whisper real.
- Validar: evento com `event_id` único + `client`/`agent` + `cost_brl>0`; Whisper com `audio_seconds>0` e custo.

REGRA: cite arquivos reais (telemetry/events.py, telemetry/pricing.py, db/models.py, orchestrator.py, audio/whisper.py). Nada genérico.
