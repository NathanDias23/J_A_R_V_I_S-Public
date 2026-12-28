# Plano de Estabilização — J.A.R.V.I.S. v10.1

Este documento registra integralmente o pedido do projeto e o plano de execução faseado para estabilizar o **J.A.R.V.I.S. v10.1** em conformidade estrita com [AGENTS.md](../AGENTS.md).

---

## 1. Pedido Original

> Você vai estabilizar o J.A.R.V.I.S. v10.1. Siga o AGENTS.md. Leia README.md, main.py,
> config.json, requirements*.txt, core/, ui/, integrations/ e tests/ antes de planejar.
>
> OBJETIVO: deixar o que já existe correto, seguro e testado.
> Não crie agentes, abas ou integrações novas.
>
> MÉTODO: salve este pedido em docs/PLANO.md. Planeje todas as fases, mas execute uma por vez.
> Ao fim de cada fase, mostre o que mudou, os comandos de verificação e a saída deles,
> e pare até eu aprovar.
>
> FASE 0 - Diagnóstico (sem alterar código)
> - Leia os testes, aponte os que podem tocar o PC, a rede ou contas reais e rode só os demais.
> - Monte uma tabela: promessa do README -> arquivo que implementa -> implementado,
>   parcial ou ausente -> teste que cobre.
> - Responda citando arquivo e linha: quais IDs de modelo estão configurados; como o servidor
>   HTTP valida Host, Origin e token; o que o Telegram pode acionar; como a confirmação do
>   Pilot funciona com --cmd; se daemon.run() inicia o Telegram.
> Entrega: docs/DIAGNOSTICO.md.
>
> FASE 1 - Modelos e provedores
> - Substitua llama-3.1-8b-instant (desligado na Groq; a indicação oficial é
>   openai/gpt-oss-20b, com reasoning_effort="low").
> - Troque gemini-2.5-flash e gemini-2.5-pro, e use thinkingLevel no Gemini 3.
>   "minimal" só onde o modelo aceitar (gemini-3.8-flash não aceita).
> - IDs de modelo só no config.json. O --doctor valida cada um na lista do provedor.
> - Erro de modelo inexistente aciona o fallback e gera um aviso visível.
> - O raciocínio do modelo nunca vai para a resposta nem para o TTS.
> Pronto quando: testes com HTTP simulado cobrem modelo desligado, fallback e streaming.
>
> FASE 2 - main.py
> - --widget, --native, --claps, --no-browser e --hud-port sem --hud, --island ou --daemon:
>   erro claro.
> - --cmd vazio, ou junto de --hud, --island, --daemon ou --telegram: erro claro.
> - --install-boot e --uninstall-boot mutuamente exclusivos e respeitando --dry-run-pc.
> - --doctor e --uninstall-boot funcionam mesmo com config.json quebrado.
> - No terminal, exceção ou Ctrl+C durante uma resposta não encerra a sessão.
> - --telegram: falha ao iniciar retorna 1 e cita as duas variáveis do .env.
> - orchestrator.shutdown() roda mesmo se telegram_bot.stop() falhar.
> Pronto quando: tests/test_main_cli.py, com build_jarvis e build_ui simulados,
> cobre cada item.
>
> FASE 3 - Segurança
> - Servidor HTTP: aceitar só Host 127.0.0.1 ou localhost na porta certa, validar Origin
>   e exigir token nos GETs sensíveis e no SSE.
> - Canais remotos: Pilot, arquivos e ações no PC negados por padrão e liberados só com
>   confirmação local.
> - A confirmação em duas etapas nunca é pulada, inclusive via --cmd.
> - Filtro de PII antes de toda chamada à nuvem (inclusive Multi-IA), de logs e de traces.
> Pronto quando: cada item tem um teste que tenta o abuso e é bloqueado, e o HUD
> (python main.py --hud --no-browser --dry-run-pc) funciona no navegador integrado.
>
> FASE 4 - Qualidade
> - pyproject.toml com lockfile (uv), ruff e GitHub Actions em windows-latest,
>   sem segredos e sem ações reais.
> - Uma única fonte para o número da versão.
> - Script, que eu rodarei com minhas chaves, para medir p50 e p95 do primeiro token
>   e do primeiro áudio.
> Pronto quando: testes e lint passam localmente e o workflow está pronto para eu enviar.
>
> FASE 5 - Documentação e licenças
> - README curto com início rápido; detalhes em docs/. Corrija versão, contagem de agentes,
>   CHANGELOG e Cerebras. Números sem medição saem.
> - Pergunte qual licença usar. Liste todo trecho derivado do OpenJarvis ou OpenUltron
>   e cumpra a Apache 2.0.

---

## 2. Regras Inegociáveis (`AGENTS.md`)

1. **Segurança operacional:**
   - Nunca executar `--install-boot`, `--uninstall-boot`, `--daemon`, `--claps`, `--auth-google`, comandos `pilot ...` reais ou envios reais de Telegram, WhatsApp ou e-mail.
   - Sempre executar o app somente com `--dry-run-pc` (sabendo que na Fase 0 `--install-boot` ainda não o respeita — corrigido na Fase 2).
   - Nunca ler, imprimir ou alterar `.env`, `data/` ou `D:\JARVIS_KB` (usar `.env.example` e diretórios temporários isolados em testes).
   - Antes de rodar qualquer teste, confirmar que não toca o PC real, a rede externa nem contas reais.
2. **Disciplina de engenharia:**
   - Correção de bug sempre começa com um teste que falha.
   - Não alterar asserções esperadas de testes existentes sem explicar explicitamente o motivo ao usuário.
   - Manter flags e exemplos `--cmd` do `README.md` funcionando; avisar antes se algum precisar mudar.
   - Conferir IDs de modelo e parâmetros de API na documentação oficial (nunca na memória).
   - Não criar agentes, abas ou integrações novas; dependência nova somente com justificativa.
   - Um commit pequeno por tarefa; nunca executar `git push`.
   - Reportar promessas do `README.md` não cumpridas pelo código sem inventar nada.
3. **Portão entre fases:**
   - Executar **uma fase por vez**; ao final de cada fase, apresentar mudanças, comandos de verificação e suas saídas, e aguardar aprovação explícita.

---

## 3. Plano Detalhado por Fase

### Fase 0 — Diagnóstico (sem alterar código)
- **Objetivo:** mapear o estado real do repositório, auditar segurança dos testes existentes, cruzar promessas do `README.md` com o código e responder às 5 perguntas diagnósticas com citação exata de arquivo e linha.
- **Atividades:**
  1. Ler integralmente `README.md`, `main.py`, `config.json`, `requirements*.txt`, `core/`, `ui/`, `integrations/` e `tests/`.
  2. Classificar todos os 118 testes nos 19 arquivos de `tests/` separando os 91 seguros dos 27 que tocam PC, rede externa ou `.env` real; executar apenas os 91 seguros.
  3. Montar a tabela `Promessa do README -> arquivo que implementa -> implementado / parcial / ausente -> teste que cobre`.
  4. Responder com `arquivo:linha` às 5 perguntas específicas (IDs de modelo; validação de `Host`, `Origin` e token no servidor HTTP; escopo do Telegram; confirmação do Pilot via `--cmd`; inicialização do Telegram em `daemon.run()`).
- **Entregáveis:** `docs/PLANO.md` e `docs/DIAGNOSTICO.md`.
- **Critério de conclusão:** zero arquivos de código modificados; 91 testes seguros passando; diagnóstico completo revisável.

---

### Fase 1 — Modelos e Provedores
- **Objetivo:** eliminar modelos desligados/inexistentes, centralizar IDs exclusivamente em `config.json`, atualizar parâmetros de thinking/reasoning conforme documentação oficial, validar modelos no `--doctor`, garantir fallback + aviso visível em erro de modelo e impedir qualquer vazamento de raciocínio para resposta/TTS.
- **Pré-requisito obrigatório (`AGENTS.md`):** consultar documentação oficial atual da Groq e da Google Gemini API antes de definir os IDs finais e os valores aceitos de `thinkingLevel`.
- **Escopo técnico:**
  1. **Groq (`config.json`, `core/llm.py`):** substituir `llama-3.1-8b-instant` por `openai/gpt-oss-20b` com `reasoning_effort="low"` no modo rápido/padrão.
  2. **Google Gemini (`config.json`, `core/llm.py`):** substituir `gemini-2.5-flash`, `gemini-2.5-pro` e o ID inválido `gemini-3.5-flash-lite` pelos IDs oficiais Gemini 3 vigentes; usar `thinkingConfig.thinkingLevel` no Gemini 3 (aplicando `"minimal"` apenas onde o modelo suportar — sem enviar `"minimal"` para modelos que recusam, como `gemini-3.8-flash` ou conforme matriz oficial verificada).
  3. **Fonte única de IDs em `config.json`:** remover strings hardcoded de IDs de modelo em `core/config.py`, `core/llm.py` (inclusive vision fallbacks em `analyze_image`), `core/connections_manager.py`, `core/setup_connectors.py`, `integrations/openultron/adapter.py`, `skills/builtin/brain_chat_skill.py` e `voice/engines.py` (carregando defaults a partir do `config.json` padrão do projeto, mantendo override explícito via `.env` apenas se o usuário definir).
  4. **Validação de modelos no `--doctor` (`core/doctor.py`):** para cada provedor configurado, consultar a lista de modelos da API do provedor (com `transport`/probe injetável para testes offline) e reportar se cada ID configurado em `config.json` existe ou está indisponível/desligado.
  5. **Fallback + aviso visível para modelo inexistente/desligado (`core/llm.py`, `core/orchestrator.py`):** detectar erros HTTP 400/404 de modelo inexistente/descomissionado tanto em `chat()` quanto em `chat_stream()` (corrigindo o fallback incorreto de stream 404 para `self.chat()` no mesmo modelo), acionar failover (outro modelo/provedor) e propagar aviso visível ao usuário (na resposta, evento do HUD e log).
  6. **Supressão total de raciocínio (`core/llm.py`, `voice/speech_prep.py`):** garantir que campos `reasoning` / `reasoning_content`, partes Gemini `thought=True`, blocos Anthropic `type="thinking"` e tags inline `<think>...</think>` (inclusive quebradas entre chunks de streaming) jamais cheguem ao texto final da resposta nem ao TTS; corrigir propagação de `enable_thinking` nos caminhos de fallback de `chat_stream()`.
- **Verificação:** criar testes com HTTP simulado (`tests/test_models_and_providers.py`) cobrindo modelo desligado/404, fallback com aviso visível, `reasoning_effort="low"`, `thinkingLevel` condicional, streaming SSE sem vazamento de raciocínio, centralização em `config.json` e `--doctor` validando catálogo do provedor; rodar todos os testes seguros.

---

### Fase 2 — `main.py`
- **Objetivo:** tornar o entrypoint CLI estrito, previsível, resiliente a `config.json` quebrado e a falhas de encerramento/sessão.
- **Escopo técnico (`main.py`, `core/daemon.py`, `core/doctor.py`, `integrations/channels/telegram_bot.py`):**
  1. **Validação de combinações de flags:**
     - `--widget`, `--native`, `--claps`, `--no-browser` e `--hud-port` sem `--hud`, `--island` ou `--daemon` → erro claro em `stderr` e código de saída não-zero.
     - `--cmd` vazio/só espaços, ou `--cmd` combinado com `--hud`, `--island`, `--daemon` ou `--telegram` → erro claro e código de saída não-zero.
     - `--install-boot` e `--uninstall-boot` mutuamente exclusivos → erro claro se passados juntos.
  2. **Respeito a `--dry-run-pc` no boot:** `install_windows_boot_autostart` e `uninstall_windows_boot_autostart` passam a aceitar `dry_run: bool = False`, simulando sem criar nem apagar arquivos no diretório Startup do Windows quando `--dry-run-pc` estiver ativo.
  3. **Resiliência a `config.json` quebrado:** `--uninstall-boot` executa sem precisar carregar `config.json`; `--doctor` captura erro de leitura/JSON inválido em `config.json`, registra o diagnóstico como falha explícita no relatório e conclui sem stacktrace não tratado.
  4. **Sessão interativa resiliente (`run_terminal_loop`):** envolver `orchestrator.handle_input(...)` em tratamento que captura exceções inesperadas e `KeyboardInterrupt` (`Ctrl+C`) durante a geração de uma resposta, exibindo mensagem clara e retornando ao prompt `Você >` sem encerrar a sessão (mantendo saída limpa quando `Ctrl+C` ou `EOF` ocorre no próprio `input()`).
  5. **Falha explícita do `--telegram`:** validar ambos `TELEGRAM_BOT_TOKEN` **e** `TELEGRAM_ALLOWED_CHAT_IDS` (tanto em modo `--telegram` puro quanto combinado com `--hud`/`--island`/`--daemon`); em caso de ausência ou falha ao iniciar, retornar código `1` e citar explicitamente ambas as variáveis do `.env`.
  6. **Shutdown garantido:** no `finally:` de `main()`, isolar `telegram_bot.stop()` em `try/except` para que `orchestrator.shutdown()` sempre execute mesmo se `telegram_bot.stop()` falhar.
- **Verificação:** criar `tests/test_main_cli.py` (com `build_jarvis` e `build_ui` simulados) cobrindo cada requisito acima com TDD (teste falhando antes da correção) e rodar a suíte segura completa.

---

### Fase 3 — Segurança
- **Objetivo:** fechar as brechas de autenticação HTTP/SSE, isolar canais remotos de ações locais no PC, impedir qualquer contorno da confirmação em duas etapas e blindar todas as saídas de nuvem, logs e traces com filtro de PII.
- **Escopo técnico:**
  1. **Servidor HTTP (`ui/server.py`, `core/security.py`, `ui/static/app.js`):**
     - `Host`: aceitar estritamente `127.0.0.1` ou `localhost` na porta ativa exata (sem abrir allowlist via host arbitrário).
     - `Origin` / `Referer` / `Sec-Fetch-Site`: validar também nos `GET`s sensíveis e no `/api/events` (SSE), além de `POST`/`DELETE`.
     - Token de sessão (`X-Jarvis-Token` ou cookie `jarvis_sid` HttpOnly `SameSite=Strict`): exigir em **todos os `GET`s sensíveis** (`/api/status`, `/api/doctor`, `/api/history`, `/api/connections`, `/api/briefing`, `/api/reminders`, `/api/office/*`, `/api/workspaces/*`, `/api/scheduler/*`, `/api/connectors/*`, `/api/evolution/*`, `/api/google/*`, `/api/cyber/*`, `/api/fusion/*`, `/api/multi-ai/*`, `/api/business/*`, `/api/mausbot/*`, `/api/voice/audio/*`, `/api/voice/gate`, `/api/gesture/status`, `/api/gods-eye`, `/api/bible/status`) e no **`/api/events` SSE**, mantendo apenas `/` e `/static/*` como bootstrap do HUD (com validação de `Host` e `Origin`).
  2. **Canais remotos (`core/orchestrator.py`, `core/permissions.py`, `integrations/channels/telegram_bot.py`, `ui/server.py`):**
     - Bloquear por padrão Pilot, operações de arquivos, ações de PC/PowerShell, MausBot e execução Polyglot/auto-evolução quando a requisição vier de canal remoto (`ChannelType.TELEGRAM`, WhatsApp, e-mail, etc.).
     - Permitir liberação apenas mediante **confirmação local** (fila de aprovação pendente confirmável exclusivamente por canal local — terminal ou HUD autenticado — nunca por `"sim"` vindo do próprio canal remoto).
  3. **Confirmação em duas etapas intransponível (`core/permissions.py`, `integrations/openultron/pilot.py`, `integrations/windows/pc_controller.py`, `core/orchestrator.py`, `config.json`):**
     - Garantir que ações sensíveis (Pilot, PowerShell, exclusão/movimentação de arquivos, encerramento de processos, reiniciar/desligar, esvaziar lixeira, envio externo) **nunca** pulem a confirmação em 2 etapas — mesmo se `execution_mode="direct"` ou `pilot_require_confirmation=false`, e inclusive via `--cmd` (onde a ação sensível retorna solicitação pendente sem executar).
     - Avaliar impacto em `config.json` (`pc_control.execution_mode`) e em testes existentes; caso alguma asserção legada precise mudar, explicar previamente ao usuário conforme `AGENTS.md`.
  4. **Filtro de PII OWASP LLM02 universal (`integrations/openultron/privacy_guard.py`, `core/security.py`, `core/llm.py`, `core/multi_ai.py`, `core/logging_config.py`, `integrations/openjarvis/telemetry.py`):**
     - Aplicar o scrubber de PII antes de **toda** chamada à nuvem (todos os clientes em `core/llm.py`, inclusive `analyze_image` e `MultiAIOrchestrator` em `core/multi_ai.py`, preservando modelos 100% locais quando aplicável), nos filtros de log (`SecretRedactingFilter` e `AuditLogger`) e nos traces (`OpenJarvisTraceStore`).
- **Verificação:**
  - Testes dedicados de tentativa de abuso bloqueada para cada um dos 4 pilares (`tests/test_security_hardening.py`).
  - Subir `python main.py --hud --no-browser --dry-run-pc` e validar o funcionamento real do HUD no navegador integrado (com token, SSE, abas e comandos seguros).

---

### Fase 4 — Qualidade
- **Objetivo:** padronizar empacotamento, reprodutibilidade, lint, CI automatizado no Windows, versão única e medição real de latência.
- **Escopo técnico:**
  1. **`pyproject.toml` + `uv.lock`:** declarar metadados do projeto, dependências principais/opcionais/dev (espelhando `requirements*.txt` ou mantendo compatibilidade) e gerar lockfile reprodutível com `uv`.
  2. **Ruff:** configurar `[tool.ruff]` no `pyproject.toml`, rodar `ruff check` e corrigir violações sem alterar semântica.
  3. **GitHub Actions (`.github/workflows/ci.yml`):** workflow em `windows-latest` sem segredos, sem ações reais no PC e sem chamadas à rede externa, executando `ruff` e a suíte segura de testes.
  4. **Fonte única de versão:** criar `core/version.py` (alinhada ao `pyproject.toml`) e consumir em `main.py`, `core/prompts.py`, `core/orchestrator.py`, `ui/server.py` e cabeçalhos de UI/API (eliminando divergências `v5.0` / `v8.1` / `v10.0` / `v10.1`).
  5. **Script de benchmark (`scripts/benchmark_latency.py`):** script CLI pronto para o usuário rodar com as próprias chaves, medindo **p50** e **p95** do tempo até o primeiro token (TTFT) e do tempo até o primeiro áudio (TTFA), com modo `--dry-run` e testes unitários para o cálculo estatístico.
- **Verificação:** testes unitários e `ruff` passando localmente; validação sintática e inspeção do workflow CI (sem `git push`).

---

### Fase 5 — Documentação e Licenças
- **Objetivo:** alinhar integralmente documentação, histórico, números reais e conformidade de licenças (Apache 2.0 para derivados de OpenJarvis/OpenUltron).
- **Escopo técnico:**
  1. **Reestruturação documental:** enxugar `README.md` para foco em visão objetiva + início rápido; mover detalhes extensos de arquitetura, módulos, abas e roteiro para arquivos em `docs/`.
  2. **Correções factuais:** unificar versão (via fonte única), corrigir contagem de agentes (**29 built-in**: 24 principais + 5 aliases legados de compatibilidade), atualizar `CHANGELOG.md`, alinhar status/documentação de **Cerebras** e remover quaisquer números de latência/RAM sem medição empírica (ex.: `< 300ms`, `< 0.2ms`, `~400 MB`).
  3. **Licença e conformidade Apache 2.0:**
     - Perguntar explicitamente ao usuário qual licença deseja adotar para o J.A.R.V.I.S.
     - Inventariar todos os arquivos/trechos derivados ou adaptados de **OpenJarvis** e **OpenUltron** (`integrations/openjarvis/`, `integrations/openultron/`, `skills/openjarvis/`, `skills/builtin/fusion_engines_skill.py`, trechos relacionados).
     - Cumprir os requisitos da Apache License 2.0 (`THIRD_PARTY_NOTICES.md` / `NOTICE`, cópia integral do texto da licença Apache 2.0, atribuição e declaração de modificações nos arquivos derivados).
- **Verificação:** revisão de links, comandos e exemplos do `README.md` contra o código real + execução da suíte segura de testes.
