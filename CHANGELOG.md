# Changelog — J.A.R.V.I.S.

Histórico consolidado das versões do J.A.R.V.I.S. (fonte única da versão atual em [pyproject.toml](pyproject.toml)).

---

## v10.1.0 — Estabilização Completa, Modelos Atuais, Blindagem Fortress, Qualidade & Apache 2.0

### Modelos e Provedores (Fase 1 + Atualização Cerebras)
- **Groq:** substituído `llama-3.1-8b-instant` (desligado) por `openai/gpt-oss-20b` com `reasoning_effort="low"` no modo rápido.
- **Google Gemini:** substituídos `gemini-2.5-flash`/`gemini-2.5-pro` por `gemini-3.5-flash-lite` (`thinkingLevel: "minimal"`) e `gemini-3.8-flash` (`thinkingLevel: "low"|"medium"|"high"`, nunca `"minimal"`).
- **Anthropic / NVIDIA NIM / Cerebras:** atualizados para `claude-haiku-5-5`, integração nativa de NVIDIA NIM (`nvidia/nemotron-3.5-lightning-30b-a3b`) e atualização do **Cerebras** de `llama-3.3-70b` (descontinuado em fev/2026) para `gpt-oss-120b` + cartão dedicado **Cerebras Inference** na aba **CONEXÕES** (total: **22 conectores**).
- **Fonte única de IDs de modelo:** todos os IDs padrão centralizados exclusivamente em `config.json` via `get_default_model_id()`.
- **Resiliência e transparência:** `--doctor` valida os modelos configurados no catálogo de cada provedor; erro de modelo inexistente/desligado aciona fallback automático com aviso visível; blocos de raciocínio (`<think>`, `reasoning`, `thought=True`, `thinking`) nunca vazam para a resposta final nem para o TTS.

### Hardening da CLI (`main.py` — Fase 2)
- Validação estrita com erro claro para flags de UI sem `--hud`/`--island`/`--daemon`, `--cmd` vazio ou conflitante e exclusividade mútua entre `--install-boot` e `--uninstall-boot` (ambos respeitando `--dry-run-pc`).
- `--doctor` e `--uninstall-boot` funcionam mesmo com `config.json` quebrado.
- Loop interativo do terminal sobrevive a exceções e `Ctrl+C` durante a resposta; `--telegram` retorna código `1` citando `TELEGRAM_BOT_TOKEN` e `TELEGRAM_ALLOWED_CHAT_IDS` quando não configurados; `orchestrator.shutdown()` sempre executa mesmo se `telegram_bot.stop()` falhar.

### Segurança Fortress (Fase 3)
- **Servidor HTTP/SSE (`ui/server.py`, `core/security.py`):** `Host` restrito a `127.0.0.1`/`localhost` na porta exata; validação de `Origin`/`Referer`/`Sec-Fetch-Site` e token de sessão (`X-Jarvis-Token` / cookie `jarvis_sid`) obrigatórios em todos os `GET`s sensíveis (`/api/*`) e no SSE `/api/events`.
- **Canais remotos:** Telegram e canais externos têm Pilot, arquivos, PC/PowerShell, MausBot, Polyglot, CyberLab, Spotify e rotinas negados por padrão, liberados apenas por aprovação explícita local (`aprovar remoto <id>`).
- **Confirmação em 2 etapas intransponível:** `pc_control.execution_mode` definido como `"safe"` e confirmação obrigatória preservada mesmo em modo `direct` e via `--cmd`.
- **Filtro PII universal (OWASP LLM02):** aplicado antes de toda chamada à nuvem (inclusive Multi-IA e visão), logs e traces (`OpenJarvisTraceStore`), incluindo detecção de CPF, telefones rotulados e chaves `csk-`.

### Qualidade, Versão Única e Benchmark (Fase 4)
- Adicionados [pyproject.toml](pyproject.toml), lockfile [uv.lock](uv.lock), configuração `ruff` (zero erros), executor seguro [scripts/run_safe_tests.py](scripts/run_safe_tests.py) e workflow GitHub Actions [.github/workflows/ci.yml](.github/workflows/ci.yml) em `windows-latest` sem segredos e sem ações reais.
- Fonte única da versão em [core/version.py](core/version.py) (lendo `pyproject.toml`), exposta em `--version`, `GET /api/status`, HTML/JS do HUD e headers `User-Agent`.
- Adicionado [scripts/benchmark_latency.py](scripts/benchmark_latency.py) para medir `p50` e `p95` reais (ou simulados via `--dry-run`) de **TTFT** (primeiro token) e **TTFA** (primeiro áudio).

### Motores Plugáveis OpenJarvis Core & OpenUltron Engine + Documentação & Licenças (Fase 5)
- **OpenJarvis Core (`integrations/openjarvis/`):** `AgentLoopGuard`, `OpenJarvisTraceStore` SQLite FTS5 com redação de PII, `OpenSkillCatalog` (`SKILL.md` / `.toml` stdlib) e `OpenJarvisAdapter` (Conductor DAG local-first + sonda loopback `127.0.0.1`).
- **OpenUltron Engine (`integrations/openultron/`):** `UltronPilotEngine` (micro-DSL, Kill-Switch Windows, bloqueio de bancos/cofres OWASP LLM06 e confirmação em 2 etapas; `click`/`point`/`type`/`press` em simulação segura), `privacy_guard.py` (OWASP LLM02) e `VoiceRoutineStore` (rotinas de voz Zero-LLM).
- **Documentação e conformidade Apache 2.0:** `README.md` enxuto com início rápido, detalhes em `docs/ARQUITETURA.md` e `docs/GUIA_USO.md`, remoção de números sem medição empírica, correção da contagem exata (**29 agentes built-in**: 24 principais + 5 aliases legados; **22 conectores**), adoção da [LICENSE](LICENSE) (Apache License 2.0), [NOTICE](NOTICE) e inventário completo em [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- **Resiliência do HUD Windows (`ui/server.py`):** fallback automático de porta caso a porta padrão `8765` esteja ocupada/reservada no sistema (`WinError 10013` / `10048`).

---

## v10.0 — Bootstrap Modular, Multi-IA Simultânea, HQ 6 Andares, Globo 3D & Aba CONEXÕES
- Refatoração arquitetural (`core/bootstrap.py` com Lazy Init), `FastModelRouter` + zero-thinking padrão, `MultiAIOrchestrator`, HQ 6 Andares, Globo 3D local CSP-safe no Olho de Deus, Glassmorphism e aba CONEXÕES plug-and-play.

---

## v9.0 — HQ 5 Andares, Olho de Deus Dallas/TX, Lab Cyber WSL, OpenMausBot & Bíblia v2
- **Voz Anti-Falso-Disparo + DSP de Duas Palmas (1000–4000 Hz) + Calibração (`voice/`):** `VoiceWakeWordListener` com validação estrita no início da fala, confiança mínima de VAD espectral e modo `push_to_talk`; `DoubleClapDetector` com filtro passa-banda `1000–4000 Hz`, janela `180–650ms` e calibração ao vivo (`POST /api/clap/calibrate`).
- **Normalização Bíblica no TTS (`voice/speech_prep.py`):** 66 livros convertidos para leitura natural (`Mateus 12:10` → *"Mateus, capítulo 12, versículo 10"*) preservando horários reais (`"às 12:10"`).
- **Clima Resiliente (`sensors/weather.py`):** Open-Meteo → wttr.in → cache persistido em `data/weather_cache.json`.
- **OpenMausBot Plugável (`integrations/mausbot/`, `skills/builtin/mausbot_skill.py`):** adaptador loopback (`127.0.0.1`) acoplado a `PermissionPolicy`, `AuditLogger` SHA-256 e Approval Broker em 2 etapas.
- **Central Embutida "WORKSPACES & IA":** painel unificado para Antigravity, Claude, Maestri e OpenMausBot + Webview local (`127.0.0.1`).
- **Olho de Deus v2 — 3 Pilares:** Dallas/Texas (vagas TI, custo de vida USD/BRL, clima, notícias e portais oficiais USCIS/Visa Bulletin/Consulado), Brasil e Mundo.
- **HQ Isométrico 5 Andares + Elevador (`1F–5F`):** prédio futurista com paisagem externa, heliponto e agentes built-in (incluindo `blue_team` e `red_team_edu`).
- **Módulo Teológico & Bíblico v2 (`sensors/bible.py`):** múltiplas traduções (NVI, ARA, ACF, NTLH, KJV, Almeida), cache em `D:\JARVIS_KB\bible_cache`, comparação lado a lado, referências cruzadas e estudos teológicos.
- **Lab de Cibersegurança WSL (`integrations/cyber_lab/`):** Blue Team (portas, hardening, logs SHA-256, headers HTTP locais, análise estática) + Red Team OWASP educacional com trava estrita `LabTargetGuard` (`127.0.0.1` / `localhost`).
- **Motor Poliglota Expandido:** suporte a 11 linguagens (adicionando Java, C# e SQL em SQLite Sandbox nativo).

---

## v8.1 — HQ Tela Cheia, Quadro de Fluxos & Comms Dock
- **HQ Isométrico Realista & Colorido (`ui/static/js/office_iso.js`):** Canvas 2D HiDPI com camada estática pré-renderizada, piso de madeira/ardósia, área de Café & Lounge, TVs/telões ao vivo, rota A\* pelos corredores e FPS/qualidade adaptativos.
- **Modo Tela Cheia (`F` / `ESC`):** palco isométrico principal, **Quadro de Fluxos** (`GET /api/office/flow`) e **Comms Dock** com microfone protegido pelo `AudioGate` (`GET /api/voice/gate` + `X-Respect-Gate: 1`).
- **Sincronização Bidirecional Maestri:** espelhamento em `.maestri/office_mirror.json`, exportação `.maestri/roles/` e consumo reverso de `.maestri/status_inbox.json` (`POST /api/maestri/pull`).

---

## v8.0 — Google Workspace, Projeto Guiado & Auto-Evolução Segura
- **Escritório Isométrico estilo "Habbo Futurista":** salão 2.5D com alternância para Grafo Radial e Drawer interativo por agente.
- **Integração Google Workspace (`--auth-google`):** Google Drive API, Google Calendar API e Gmail API com autodetecção de `credentials.json`.
- **Fluxo Guiado de Criação de Projetos (`skills/builtin/project_wizard_skill.py`):** entrevista em 3 perguntas aceitando *"você decide"*, registro em SQLite + Segundo Cérebro e entrega com abertura automática.
- **Motor de Auto-Evolução Segura (`core/self_evolution.py`):** snapshot versionado em `backups/evolution/`, validação sintática/testes e rollback automático.

---

## v7.0 — Autonomia Proativa, Semântica Híbrida & Arquitetura Modular
- **Agendador Proativo (`core/scheduler.py`):** parser de expressões PT-BR, alertas `reminder.due` e rotinas recorrentes.
- **Ilha Dinâmica Always-on-Top (`ui/native_island.py`):** suporte a `pywebview` frameless ou overlay Win32 `HWND_TOPMOST`.
- **Memória Semântica Híbrida (`memory/semantic.py`):** SQLite FTS5 (BM25) + vetores locais via Reciprocal Rank Fusion (RRF).
- **Pipelines Encadeados Multi-Agente com Selo QA (`integrations/agents/pipelines.py`):** DAGs `campanha_afiliados`, `entrega_tecnica` e `relatorio_executivo`.
- **Fontes Reais no Radar de Afiliados (`integrations/business/sources.py`):** consulta ao Mercado Livre Brasil + histórico de preços.
- **Wake-Word Neural, VAD Espectral Adaptativo & Barge-In (`voice/neural_wake.py`, `voice/audio_gate.py`).**
- **Assistente de Conectores (`core/setup_connectors.py`) & Atalhos 1-Clique (`scripts/Abrir_JARVIS_*.bat`).**
