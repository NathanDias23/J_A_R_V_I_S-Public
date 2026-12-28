# Arquitetura e Capacidades — J.A.R.V.I.S. v10.1.0

Este documento concentra os detalhes arquiteturais, módulos, provedores, segurança e limites reais do **J.A.R.V.I.S. v10.1.0** (mantendo o [README.md](../README.md) enxuto para início rápido).

---

## 1. Estrutura Modular do Repositório

```text
J_A_R_V_I_S/
├── main.py                              # Entrypoint CLI / HUD / Daemon com Lazy Init e validação estrita de flags
├── pyproject.toml                       # Metadados, fonte única da versão (10.1.0), dependências, uv e ruff
├── uv.lock                              # Lockfile reprodutível (uv)
├── config.json                          # Fonte única de IDs de modelo, persona ({version}), segurança e módulos
├── .env.example                         # Modelo de variáveis de ambiente (.env real nunca é versionado)
├── requirements.txt                     # Dependências principais (compatibilidade pip)
├── requirements-optional.txt            # Extras opcionais pesados (pywebview, openwakeword, faster-whisper, opencv/mediapipe)
├── docker-compose.yml                   # Perfis opcionais (--profile local-llm / --profile whatsapp)
├── LICENSE / NOTICE / THIRD_PARTY_NOTICES.md  # Conformidade Apache License 2.0
├── CHANGELOG.md                         # Histórico consolidado (v7.0–v10.1.0)
├── .github/workflows/ci.yml             # CI GitHub Actions (windows-latest, ruff + suíte segura, sem segredos)
├── core/
│   ├── version.py                       # Leitura única de [project].version do pyproject.toml
│   ├── bootstrap.py                     # Fábricas modulares: build_core, build_integrations, build_voice, build_ui
│   ├── config.py                        # Carregamento tipado (.env + config.json) e get_default_model_id()
│   ├── llm.py / llm_types.py / llm_context.py  # MultiProviderLLMRouter, FastModelRouter, streaming e filtro de raciocínio
│   ├── multi_ai.py                      # MultiAIOrchestrator (consultas paralelas, revisão cruzada e consenso)
│   ├── security.py                      # Fortress HTTP Guard, SSRF, prompt injection e redação universal de PII/segredos
│   ├── permissions.py                   # PermissionPolicy (confirmação em 2 etapas intransponível)
│   ├── connections_manager.py           # Backend da aba CONEXÕES (22 conectores, escrita atômica .env, probes HTTP)
│   ├── doctor.py                        # Diagnóstico completo (--doctor) com validação de modelos nos provedores
│   ├── orchestrator.py                  # Máquina de estados, isolamento de canais remotos e attach_runtime_services()
│   └── ack.py / background.py / daemon.py / events.py / logging_config.py / models.py / polyglot.py / prompts.py / router.py / scheduler.py / self_evolution.py / setup_connectors.py / tools.py
├── integrations/
│   ├── agents/                          # factory.py (29 agentes built-in), office.py (6 andares), pipelines.py
│   ├── openjarvis/                      # Adaptador OpenJarvis Core (Apache 2.0 — LoopGuard, TraceStore FTS5, SKILL.md, Conductor DAG)
│   ├── openultron/                      # Adaptador OpenUltron Engine (Apache 2.0 — Pilot DSL, PII OWASP LLM02, Rotinas Zero-LLM)
│   ├── channels/                        # Telegram Bot (long-polling + whitelist chat_id/sender_id + bloqueio remoto)
│   └── business/ / cyber_lab/ / google/ / maestri/ / mausbot/ / messaging/ / spotify/ / windows/
├── memory/ & knowledge_base/            # SQLite FTS5 + busca semântica híbrida (RRF) + Obsidian Vault (D:\JARVIS_KB + fallback)
├── sensors/                             # Clima resiliente, Finanças, Bíblia v2 (66 livros), Olho de Deus 3 Pilares, Gesture 3D
├── voice/                               # AudioGate duplex, DoubleClap DSP 1–4kHz, WakeListener, SpeechPrep bíblico, TTS/STT
├── ui/
│   ├── server.py                        # Servidor REST + SSE local (127.0.0.1, Host/Origin/token em GETs, POSTs, DELETEs e SSE)
│   ├── native_island.py                 # Ilha Dinâmica Always-on-Top
│   └── static/                          # index.html, styles.css, css/glassmorphism_v10.css, js/*.js
├── skills/
│   ├── builtin/                         # Skills internas do núcleo
│   ├── openjarvis/                      # Catálogo declarativo SKILL.md (local-first-audit)
│   └── custom/                          # Extensões do usuário
├── scripts/
│   ├── benchmark_latency.py             # Benchmark de p50/p95 de TTFT e TTFA (--dry-run ou chaves reais)
│   ├── run_safe_tests.py                # Executor seguro da suíte de testes offline (CI e local)
│   └── Abrir_JARVIS_*.bat               # Lançadores Windows
├── docs/                                # Documentação detalhada (ARQUITETURA, GUIA_USO, DIAGNOSTICO, PLANO)
└── tests/                               # Suíte unittest (testes seguros + inventário de risco em docs/DIAGNOSTICO.md)
```

---

## 2. Bootstrap Modular & Lazy Init (`core/bootstrap.py`, `main.py`)

- **Fábricas desacopladas:** `build_core()`, `build_integrations()`, `build_voice()` e `build_ui()`, integradas via `orchestrator.attach_runtime_services()`.
- **Lazy Init:** comandos leves (`--cmd`, `--doctor`, `--setup-connectors`, `--auth-google`) não inicializam threads de voz, `ProactiveScheduler` nem `GestureTelemetryController`.
- **Resiliência de CLI (`main.py`):**
  - `--uninstall-boot` e `--doctor` funcionam mesmo com `config.json` corrompido.
  - `--install-boot` e `--uninstall-boot` são mutuamente exclusivos e respeitam `--dry-run-pc`.
  - No loop interativo do terminal, exceções e `Ctrl+C` durante uma resposta não encerram a sessão.
  - `orchestrator.shutdown()` sempre é executado no encerramento, mesmo que `telegram_bot.stop()` falhe.

---

## 3. Roteador Multi-Provedor, Modelos e Voz (`core/llm.py`, `core/multi_ai.py`, `voice/`)

### 3.1 Fonte única de IDs de modelo ([config.json](../config.json))

Todos os IDs de modelo padrão vivem exclusivamente em `config.json` e são consultados via `get_default_model_id()`:

| Provedor | Chave em `config.json` | Modelo padrão atual | Parâmetros / Notas |
| :--- | :--- | :--- | :--- |
| **Groq (rápido)** | `llm.fast_model` | `openai/gpt-oss-20b` | `reasoning_effort="low"` por padrão (substituiu `llama-3.1-8b-instant`) |
| **Groq (principal)** | `llm.model` | `openai/gpt-oss-120b` | `reasoning_effort="low"` no modo rápido; estendido no Modo Sagaz |
| **Groq (visão)** | `llm.groq_vision_model` | `meta-llama/llama-4-scout-17b-16e-instruct` | Análise multimodal |
| **Groq (STT)** | `voice.whisper_groq_model` | `whisper-large-v3-turbo` | Transcrição Whisper via Groq |
| **Google Gemini (padrão)** | `llm.gemini_model` | `gemini-3.5-flash-lite` | `thinkingConfig.thinkingLevel="minimal"` no modo rápido |
| **Google Gemini (profundo)** | `llm.gemini_deep_model` | `gemini-3.8-flash` | `thinkingConfig.thinkingLevel` (`low`/`medium`/`high`; nunca `"minimal"`) |
| **NVIDIA NIM** | `llm.nvidia_model` / `openultron.nvidia_model` | `nvidia/nemotron-3.5-lightning-30b-a3b` | Endpoint `https://integrate.api.nvidia.com/v1` |
| **Anthropic Claude** | `llm.claude_model` | `claude-haiku-5-5` | API Messages (`anthropic-version: 2023-06-01`) |
| **OpenAI** | `llm.openai_model` | `gpt-4o-mini` | Chat Completions OpenAI |
| **OpenRouter** | `llm.openrouter_model` / `openrouter_vision_model` | `openrouter/free` | Gateway com roteamento gratuito |
| **Cerebras** | `llm.cerebras_model` | `gpt-oss-120b` | `reasoning_effort="low"` por padrão (substituiu `llama-3.3-70b` descontinuado em fev/2026); suporta `CEREBRAS_API_KEYS` e `CEREBRAS_API_KEY` |
| **Ollama (local/nuvem)** | `llm.local_ollama_model` / `llm.ollama_model` | `llama3.2` | Loopback `http://127.0.0.1:11434/v1` |

- **Fallback + aviso visível:** erros HTTP 400/404 de modelo inexistente/desligado acionam failover automático para o próximo modelo/provedor e adicionam aviso explícito à resposta e aos logs.
- **Validação no `--doctor`:** `JarvisDoctor._check_configured_models()` consulta o catálogo de modelos de cada provedor configurado e reporta IDs inválidos ou descontinuados.
- **Zero vazamento de raciocínio:** `strip_model_reasoning()`, `ThinkingStreamFilter` e `sanitize_text_for_speech()` removem blocos `<think>`, `<thinking>`, `<thought>`, `<reasoning>`, campos `reasoning`/`reasoning_content`, partes Gemini `thought=True` e blocos Anthropic `thinking` antes de exibir ou enviar ao TTS.
- **Streaming + TTS incremental:** `SentenceStreamBuffer` (`core/ack.py`) agrupa deltas em frases completas; `voice/` oferece `AudioGate` anti-eco, detector acústico de duas palmas (`1000–4000 Hz`) e normalização bíblica dos 66 livros (`Mateus 12:10` → *"Mateus, capítulo 12, versículo 10"*).
- **Orquestração Multi-IA (`core/multi_ai.py`):** executa consultas paralelas em todos os provedores configurados (`Groq`, `Gemini`, `NVIDIA NIM`, `Claude`, `OpenAI`, `OpenRouter`, `Cerebras`, `Ollama`) com cálculo de convergência e síntese cruzada.

---

## 4. Arquitetura de Segurança Fortress

1. **Servidor HTTP/SSE local (`core/security.py`, `ui/server.py`):**
   - Bind estrito em `127.0.0.1`.
   - Cabeçalho `Host` aceita apenas `127.0.0.1` ou `localhost` na porta ativa exata (proteção anti-DNS-Rebinding).
   - `Origin`, `Referer` e `Sec-Fetch-Site` validados tanto em `GET`s sensíveis e SSE quanto em `POST`/`DELETE` (`Origin: null` e `cross-site`/`same-site` bloqueados).
   - Token criptográfico por sessão (`X-Jarvis-Token` ou cookie `jarvis_sid` `HttpOnly; SameSite=Strict`) exigido em **todos** os endpoints `/api/*` e no stream SSE `/api/events`.
2. **Isolamento de canais remotos (`core/orchestrator.py`, `core/tools.py`):**
   - Comandos recebidos por canais remotos (`ChannelType.TELEGRAM`, `API`, etc.) têm **Pilot, manipulação de arquivos, ações de PC/PowerShell, MausBot, Polyglot, CyberLab, Spotify e rotinas** negados por padrão.
   - A liberação ocorre somente mediante aprovação explícita por canal local (`aprovar remoto <id>` / `negar remoto <id>` no terminal ou HUD autenticado) — tentativas de auto-aprovação pelo canal remoto são bloqueadas.
3. **Confirmação em duas etapas intransponível (`core/permissions.py`, `integrations/openultron/pilot.py`):**
   - `config.json` usa `pc_control.execution_mode: "safe"` por padrão.
   - Mesmo em modo `direct`, ações destrutivas/sensíveis (Pilot, PowerShell, exclusão/movimentação de arquivos, processos, energia, lixeira) exigem confirmação explícita em 2 etapas, inclusive em chamadas `--cmd`.
4. **Filtro universal de PII e segredos OWASP LLM02 (`integrations/openultron/privacy_guard.py`, `core/security.py`):**
   - Redação automática de cartões (Luhn), CPF, telefones rotulados, OTP/2FA, senhas rotuladas, chaves de API (`nvapi-`, `csk-`, `gsk_`, `sk-`, `AIza`, `ghp_`/`github_pat_`, AWS, Slack, Telegram, JWT, chaves privadas) e headers `Authorization`/`Cookie` antes de **toda** chamada a provedores de nuvem (incluindo visão e Multi-IA), nos logs (`SecretRedactingFilter` / `AuditLogger`) e nos traces (`OpenJarvisTraceStore`).

---

## 5. HQ Isométrico de 6 Andares — 29 Agentes Built-in (`integrations/agents/factory.py`)

O catálogo `DEFAULT_BLUEPRINTS` contém exatamente **29 agentes built-in**: **24 especialistas principais** distribuídos em 6 andares + **5 aliases legados** mantidos para compatibilidade de pipelines (`v7`–`v9`).

| Andar | Área | Especialistas Principais (24) | Aliases Legados de Compatibilidade (5) |
| :--- | :--- | :--- | :--- |
| **1F** | Comando, Triagem & Rotina | `jarvis_maestro`, `triagem`, `agenda_rotina`, `sentinela`, `openultron_pilot` | — |
| **2F** | Engenharia, RPA & Poliglota | `engenheiro_python`, `arquiteto_poliglota`, `qa_revisor`, `devops_docker`, `openjarvis_core` | `engenheiro`, `organizador` |
| **3F** | Negócios, Afiliados & Conteúdo | `radar_shopee`, `radar_ml`, `copy_video`, `estrategista_receita` | `afiliados`, `operacoes` |
| **4F** | Cibersegurança (Lab WSL `127.0.0.1`) | `blue_team`, `red_team_edu`, `auditor_codigo` | — |
| **5F** | Expansão Global (Dallas/TX) & Estudos | `scout_dallas`, `tutor_ads`, `coach_ingles` | — |
| **6F** | Biblioteca, Teologia, Música & 2º Cérebro | `pesquisador_web`, `teologo_biblico`, `produtor_musical`, `curador_memoria` | `pesquisador` |

---

## 6. Aba CONEXÕES — 22 Conectores (`core/connections_manager.py`)

- **IAs & Voz (9):** Groq, Google Gemini, Anthropic Claude, OpenAI / GPT, OpenRouter, **Cerebras Inference**, Ollama (Local), ElevenLabs TTS, Fish Audio TTS.
- **Comunicação & Produtividade (7):** WhatsApp (Evolution/Cloud), Telegram Bot, E-mail (IMAP/SMTP), Google Workspace (OAuth2), GitHub, Notion, Spotify.
- **Automação & Sistema (6):** Maestri, Antigravity IDE, OpenMausBot, OpenJarvis Core, OpenUltron Engine (inclui OmniRoute loopback e NVIDIA NIM), HD Externo (`D:\JARVIS_KB`).

Credenciais salvas são sempre mascaradas no `GET /api/connections`, gravadas atomicamente no `.env` preservando comentários/outras chaves e testáveis pelo botão **Testar Conexão**.

---

## 7. Modo Deus, OpenJarvis Core e OpenUltron Engine (Estado Real)

- **Modo Deus (`sensors/gods_eye.py`, `ui/static/js/gods_eye_globe.js`):** Globo 3D local CSP-safe sem CDNs externos, com 3 pilares (Dallas/Texas, Brasil e Mundo) e pausa automática de animações quando a aba fica inativa.
- **OpenJarvis Core (`integrations/openjarvis/` — derivado sob Apache 2.0):**
  - `AgentLoopGuard`: detecção SHA-256 de chamadas idênticas, ping-pong (`A-B-A-B` / `A-B-C-A-B-C`), `poll_tool_budget` e compressão de contexto em 4 estágios.
  - `OpenJarvisTraceStore`: SQLite WAL + FTS5 com inicialização preguiçosa e estimativas comparativas de custo/energia (com redação de PII).
  - `OpenSkillCatalog`: parser stdlib de manifestos `SKILL.md` / `.toml` com varredura anti-prompt-injection.
  - `OpenJarvisAdapter`: Conductor DAG local-first conectado ao `MultiProviderLLMRouter` e sonda loopback sob demanda (`127.0.0.1`).
- **OpenUltron Engine (`integrations/openultron/` — derivado sob Apache 2.0):**
  - `privacy_guard.py`: escudo PII OWASP LLM02 integrado globalmente às chamadas de nuvem, logs e traces.
  - `routines.py`: motor determinístico JSON de rotinas de voz Zero-LLM executadas passo a passo pelo orquestrador.
  - `pilot.py` (*nota de transparência*): possui parser da micro-DSL (`open`, `click`, `point`, `type`, `press`, `scroll`, `wait`, `say`, `done`), Kill-Switch Windows (`Esc` 2× ou movimento do mouse > 40px via `ctypes`), bloqueio de janelas bancárias/cofres de senha e confirmação obrigatória em 2 etapas. Atualmente, `open`, `wait`, `say` e `done` executam ações reais via `pc_controller`/`PermissionPolicy`, enquanto `click`, `point`, `type` e `press` **operam em modo de simulação segura** (sem injetar cliques/teclas UIA reais na área de trabalho).
