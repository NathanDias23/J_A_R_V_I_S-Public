# Diagnóstico Técnico — J.A.R.V.I.S. v10.1 (Fase 0)

> **Regra da Fase 0:** nenhuma linha de código-fonte foi alterada. Este diagnóstico foi produzido pela leitura integral de `README.md`, `main.py`, `config.json`, `requirements*.txt`, `core/`, `ui/`, `integrations/`, `skills/`, `sensors/`, `voice/` e `tests/`.
>
> **Observação de estado do repositório:** ao iniciar a Fase 0, o `git status` já continha alterações prévias da fusão v10.1 não commitadas no working tree (`AGENTS.md`, `integrations/openjarvis/`, `integrations/openultron/`, `skills/builtin/fusion_engines_skill.py`, `skills/openjarvis/`, `tests/test_openjarvis_openultron_fusion.py` e arquivos modificados). Nenhuma dessas alterações foi modificada ou revertida.

---

## 1. Auditoria da Suíte de Testes (`tests/`)

A descoberta via `unittest.TestLoader().discover('tests')` (Python 3.14.7) encontrou **118 testes** distribuídos em **19 arquivos**:

- **9 arquivos integralmente seguros (48 testes)** — executados e aprovados (**48/48 OK**).
- **10 arquivos parcialmente seguros (70 testes)** — **43 testes seguros** executados e aprovados (**43/43 OK**) e **27 testes com risco** **não executados** por poderem tocar o PC real, a rede externa ou `.env`/contas reais.
- **Total executado na Fase 0:** **91/91 testes seguros OK** (`0` falhas, `0` erros); **27 testes com risco pulados**.

### 1.1 Resumo por Arquivo de Teste

| Arquivo (`tests/`) | Total | Seguros (rodados) | Com risco (pulados) | Classificação | Motivo principal do risco |
| :--- | :---: | :---: | :---: | :--- | :--- |
| `test_knowledge_base_fallback.py` | 2 | 2 | 0 | Seguro | Isolado em `TemporaryDirectory`. |
| `test_llm_and_rotation.py` | 5 | 5 | 0 | Seguro | HTTP 100% simulado (`transport` falso). |
| `test_permissions_and_pc.py` | 6 | 6 | 0 | Seguro | `dry_run=True` + `TemporaryDirectory`. |
| `test_router_and_skills.py` | 4 | 4 | 0 | Seguro | Em memória + `TemporaryDirectory`. |
| `test_memory_and_orchestrator.py` | 5 | 5 | 0 | Seguro | Usa `dry_run_pc=False`, porém restrito ao `TemporaryDirectory` (apaga apenas `tmp/docs/rascunho.txt`). |
| `test_gods_eye_local_first_and_health.py` | 9 | 9 | 0 | Seguro | HTTP simulado, servidor apenas em `127.0.0.1:0` e `TemporaryDirectory`. |
| `test_tool_use_voice_and_fts5.py` | 7 | 7 | 0 | Seguro | Transportes/sensores simulados e `TemporaryDirectory`. |
| `test_v9_bloco1_critical_fixes.py` | 5 | 5 | 0 | Seguro | `base_dir=tmp`, HTTP simulado, servidor loopback. |
| `test_v10_mega_upgrade.py` | 5 | 5 | 0 | Seguro | `http_probe` simulado, loopback (`127.0.0.1:0` / `:11434`), `base_dir=tmp`. |
| `test_audiogate_fast_llm_native_os_and_drive_d.py` | 7 | 6 | 1 | Parcial | Subprocesso real `node` com `dry_run=False`. |
| `test_etapa0_and_etapa1_evolution.py` | 12 | 7 | 5 | Parcial | Lê `.env` real (`load_config()`), HTTP a APIs bíblicas, grava `.maestri/` real, ping TCP `1.1.1.1:443`, subprocesso `node`. |
| `test_native_clap_agents_maestri_polyglot.py` | 8 | 5 | 3 | Parcial | Varre `%TEMP%` real, `docker info`, `sounddevice`, Startup do Windows, ping `1.1.1.1:443`, subprocessos `node`/`python`. |
| `test_openjarvis_openultron_fusion.py` | 3 | 2 | 1 | Parcial | `base_dir=PROJECT_ROOT` grava `.maestri/` + `doctor.run_all()` executa `docker info`, `sounddevice` e verifica Startup real. |
| `test_pdf_hud_and_voice.py` | 5 | 4 | 1 | Parcial | `GET /api/status` dispara ping TCP real para `1.1.1.1:443`. |
| `test_security_fortress_bible_vision_and_memory.py` | 12 | 8 | 4 | Parcial | `base_dir=Path.cwd()` grava `.maestri/office_mirror.json` real + HTTP real a APIs bíblicas. |
| `test_v7_full_evolution.py` | 7 | 4 | 3 | Parcial | `build_jarvis` sem `base_dir=tmp` grava `.maestri/` real + pesquisa web real em `pesquisador`. |
| `test_v8_1_hq_fullscreen.py` | 4 | 2 | 2 | Parcial | `build_jarvis` sem `base_dir=tmp` grava `.maestri/` real + `/api/maestri/pull` toca `.maestri/status_inbox.json` real. |
| `test_v8_habbo_evolution_and_google.py` | 6 | 1 | 5 | Parcial | `build_jarvis` sem `base_dir=tmp` grava `.maestri/` real, subprocesso `python -c` real, HTTP real em `build_proactive_briefing()`. |
| `test_v9_bloco2_supermodules.py` | 6 | 4 | 2 | Parcial | DNS externo real (`socket.getaddrinfo`) em `LabTargetGuard` + HTTP real a APIs bíblicas. |
| **TOTAL** | **118** | **91** | **27** | — | — |

### 1.2 Relação Completa dos 27 Testes com Risco (Não Executados)

#### A. Contas / `.env` real (1 teste)
1. `tests/test_etapa0_and_etapa1_evolution.py:125` (`test_wake_listener_gate_unpack_and_echo_guard`) — na linha `134`, chama `load_config()` sem `env_path`, carregando o `.env` real do repositório e autodetectando `credentials.json` do workspace.

#### B. Rede externa / DNS real (10 testes — alguns também tocam o PC)
2. `tests/test_pdf_hud_and_voice.py:123` (`test_hud_http_server_status_command_and_custom_face`) — `GET /api/status` chama `SystemStatusSensor.collect()`, que abre thread de ping TCP real para `1.1.1.1:443` (`sensors/system_status.py:145`).
3. `tests/test_etapa0_and_etapa1_evolution.py:69` (`test_bible_job_vs_john_disambiguation`) — consulta HTTP real a `abibliadigital.com.br` / `bible-api.com`.
4. `tests/test_etapa0_and_etapa1_evolution.py:291` (`test_hud_new_v6_endpoints_and_fast_status`) — `build_jarvis` sem `base_dir=tmp` (grava `.maestri/office_mirror.json` real em `core/bootstrap.py:229`) + `GET /api/status` (ping TCP `1.1.1.1:443`).
5. `tests/test_native_clap_agents_maestri_polyglot.py:179` (`test_agent_factory_create_persist_dispatch_and_remove`) — `diagnose_pc_health()` varre `%TEMP%` real + `SystemStatusSensor.collect()` pinga `1.1.1.1:443`.
6. `tests/test_native_clap_agents_maestri_polyglot.py:304` (`test_doctor_and_hud_v5_new_endpoints`) — `jarvis doctor` e `GET /api/doctor` executam `docker info`, `sounddevice.query_devices()` e inspecionam pasta Startup real do Windows; `GET /api/status` pinga `1.1.1.1:443`.
7. `tests/test_security_fortress_bible_vision_and_memory.py:395` (`test_spiritual_mentor_skill_and_kb_save`) — passa `base_dir=Path.cwd()` (grava `.maestri/` real) e executa `versiculo Salmos 23` fazendo HTTP real a APIs bíblicas.
8. `tests/test_v7_full_evolution.py:154` (`test_04_multi_agent_dag_pipeline_with_qa_seal`) — `build_jarvis` sem `base_dir=tmp` (grava `.maestri/` real) + agente `pesquisador` chama `web_research.research_topic()` na internet real.
9. `tests/test_v8_habbo_evolution_and_google.py:230` (`test_05_proactive_briefing_and_evolution_commands`) — `build_jarvis` sem `base_dir=tmp` (grava `.maestri/` real) + `build_proactive_briefing()` faz HTTP real a Open-Meteo/wttr.in, AwesomeAPI e Google News RSS.
10. `tests/test_v9_bloco2_supermodules.py:205` (`test_cyber_lab_strict_localhost_guard_blue_and_red_educational`) — `LabTargetGuard.validate_http_target("https://google.com")` e `"scanme.nmap.org"` disparam consulta DNS real via `socket.getaddrinfo()` (`integrations/cyber_lab/guard.py:35`).
11. `tests/test_v9_bloco2_supermodules.py:248` (`test_hud_v9_all_supermodule_endpoints_and_ui_assets`) — `comparar versoes Mateus 12:10` dispara HTTP real a `abibliadigital.com.br` e `bible-api.com`.

#### C. PC real / Escrita fora de `tmp` / Subprocessos reais / Hardware (16 testes adicionais)
12. `tests/test_audiogate_fast_llm_native_os_and_drive_d.py:288` (`test_memory_unified_on_external_drive_with_fallback_sync_and_polyglot_fs_indexer`) — instancia `PolyglotEvolutionEngine` com `dry_run=False` e executa subprocesso real `node` em `Path.cwd()/modules/polyglot`.
13. `tests/test_etapa0_and_etapa1_evolution.py:190` (`test_reminders_growth_business_and_orchestrator_async`) — `build_jarvis` sem `base_dir=tmp` grava `.maestri/office_mirror.json` no diretório real do projeto (`core/bootstrap.py:229`).
14. `tests/test_etapa0_and_etapa1_evolution.py:250` (`test_polyglot_typescript_json_contract`) — executa subprocesso real `node --experimental-strip-types` (`dry_run=False`).
15. `tests/test_native_clap_agents_maestri_polyglot.py:220` (`test_polyglot_node_execution_and_safe_evolution_rollback`) — executa subprocessos reais `node` e `python` (`dry_run=False`).
16. `tests/test_openjarvis_openultron_fusion.py:158` (`test_end_to_end_fusion_orchestrator_hq_connections_doctor_and_http`) — passa `base_dir=PROJECT_ROOT` (grava `.maestri/` real) e chama `orch.doctor.run_all()` (executa `docker info`, `sounddevice.query_devices()` e inspeciona Startup do Windows).
17. `tests/test_security_fortress_bible_vision_and_memory.py:215` (`test_hud_fortress_dns_rebinding_csrf_and_headers`) — passa `base_dir=Path.cwd()`, gravando `.maestri/office_mirror.json` no repo real.
18. `tests/test_security_fortress_bible_vision_and_memory.py:316` (`test_prompt_injection_firewall_blocks_auto_powershell`) — passa `base_dir=Path.cwd()`, gravando `.maestri/office_mirror.json` no repo real.
19. `tests/test_security_fortress_bible_vision_and_memory.py:471` (`test_sensor_fixes_http_finance_gods_eye_and_regex_routing`) — passa `base_dir=Path.cwd()`, gravando `.maestri/office_mirror.json` no repo real.
20. `tests/test_v7_full_evolution.py:205` (`test_06_always_on_top_island_and_connector_setup_assistant`) — `build_jarvis` sem `base_dir=tmp` grava `.maestri/office_mirror.json` real.
21. `tests/test_v7_full_evolution.py:221` (`test_07_hud_modular_frontend_e2e_assets_dom_and_v7_endpoints`) — `build_jarvis` sem `base_dir=tmp` grava `.maestri/office_mirror.json` real.
22. `tests/test_v8_1_hq_fullscreen.py:124` (`test_03_transcribe_strict_duplex_guard_blocks_during_speaking_and_cooldown`) — `build_jarvis` sem `base_dir=tmp` grava `.maestri/office_mirror.json` real.
23. `tests/test_v8_1_hq_fullscreen.py:187` (`test_04_hud_v8_1_hq_fullscreen_dom_assets_flow_and_maestri_sync`) — `build_jarvis` sem `base_dir=tmp` grava `.maestri/office_mirror.json` real + `POST /api/maestri/pull` lê/renomeia `.maestri/status_inbox.json` real se existir.
24. `tests/test_v8_habbo_evolution_and_google.py:50` (`test_01_google_workspace_autodetect_and_skill`) — `build_jarvis` sem `base_dir=tmp` grava `.maestri/office_mirror.json` real.
25. `tests/test_v8_habbo_evolution_and_google.py:88` (`test_02_guided_project_wizard_full_flow_and_cancel`) — `build_jarvis` sem `base_dir=tmp` grava `.maestri/office_mirror.json` real.
26. `tests/test_v8_habbo_evolution_and_google.py:128` (`test_03_self_evolution_security_snapshot_pass_rollback_and_auto_rollback`) — executa subprocesso real `python -c` no comando de verificação da auto-evolução.
27. `tests/test_v8_habbo_evolution_and_google.py:265` (`test_06_hud_v8_habbo_office_assets_and_api_e2e`) — `build_jarvis` sem `base_dir=tmp` grava `.maestri/office_mirror.json` real.

### 1.3 Execução dos 91 Testes Seguros (Verificação da Fase 0)

- **Lote 1 (9 módulos integralmente seguros — 48 testes):**
  ```powershell
  python -m unittest tests.test_knowledge_base_fallback tests.test_llm_and_rotation tests.test_permissions_and_pc tests.test_router_and_skills tests.test_memory_and_orchestrator tests.test_gods_eye_local_first_and_health tests.test_tool_use_voice_and_fts5 tests.test_v9_bloco1_critical_fixes tests.test_v10_mega_upgrade -v
  ```
  Resultado: **48 testes executados — OK**.
- **Lote 2 (43 métodos seguros dos 10 módulos parciais):**
  Executados individualmente por caminho completo `tests.<modulo>.<Classe>.<metodo>` excluindo os 27 métodos listados na seção 1.2.
  Resultado: **43 testes executados — OK**.

---

## 2. Tabela de Rastreabilidade: Promessas do `README.md` vs. Código vs. Testes

| Promessa do `README.md` | Arquivo(s) que implementa(m) | Status | Teste(s) que cobrem | Achados / Discrepâncias |
| :--- | :--- | :---: | :--- | :--- |
| **Versão v10.1 consistente** (README mistura `v10.1` no título/seção 6 com `v10.0` nas seções 1, arquitetura e roteiro; árvore cita `CHANGELOG.md` "v7.0–v9.0") | `main.py:1,70,72`, `config.json:9,10`, `core/prompts.py:1,23`, `core/orchestrator.py:321`, `ui/static/index.html:6,98,618,642,720`, `ui/static/app.js:1648`, `CHANGELOG.md:7` | **Parcial** | Nenhum | Versões divergentes no código: `v10.1` (README/CHANGELOG), `v10.0` (main/config/prompts/HTML), `v8.1` (HQ HTML), `v5.0` (`orchestrator.py:321` e `app.js:1648`). Não há fonte única da versão. |
| **Fábricas modulares & Lazy Init** (`build_core`, `build_integrations`, `build_voice`, `build_ui`, `attach_runtime_services`) | `core/bootstrap.py`, `core/orchestrator.py`, `main.py:165-179` | **Implementado** | `test_v10_mega_upgrade.py:57` | Funciona; porém `main.py` falha se `config.json` estiver corrompido mesmo em `--doctor` ou `--uninstall-boot`. |
| **Wake-Word via `BackgroundTaskManager`** | `core/bootstrap.py`, `voice/wake_listener.py`, `core/background.py` | **Implementado** | `test_native_clap_agents_maestri_polyglot.py:156,354`, `test_v9_bloco1_critical_fixes.py:143` | Inline wake dispatch usa fila assíncrona controlada. |
| **Roteador LLM `< 300ms` / `~300ms` + Zero *Thinking* por padrão** (`FastModelRouter`, `llama-3.1-8b-instant`, `thinkingBudget: 0`, `reasoning_effort: low`, Modo Sagaz) | `core/llm.py:173-174,316-317,625-626,796-797`, `core/llm_context.py`, `skills/builtin/brain_chat_skill.py`, `config.json:17-24` | **Parcial** | `test_v10_mega_upgrade.py:90`, `test_audiogate_fast_llm_native_os_and_drive_d.py:163` | 1) `llama-3.1-8b-instant` foi **desligado na Groq**; 2) `gemini-3.5-flash-lite` não é ID oficial e `thinkingBudget: 0` está desatualizado para Gemini 3 (`thinkingLevel`); 3) `< 300ms` não tem medição real de TTFT em rede (só o classificador local `FastModelRouter.decide()` é cronometrado no teste); 4) tags `<think>...</think>` e blocos `thinking` não são filtrados universalmente em todos os clientes/streaming. |
| **Streaming Real + TTS por Sentença** (`SentenceStreamBuffer`) | `core/llm.py:276-425,771-885`, `voice/speech_prep.py`, `skills/builtin/brain_chat_skill.py` | **Parcial** | `test_etapa0_and_etapa1_evolution.py:140` | Streaming SSE existe, mas: (a) sem testes simulando stream SSE real (testes usam `transport` falso que cai em `self.chat()` síncrono); (b) HTTP 404 de modelo no stream volta para `self.chat()` no mesmo modelo em vez de acionar failover limpo; (c) `enable_thinking` não é repassado no fallback de `chat_stream`. |
| **Orquestração Multi-IA Simultânea** (`Groq`, `Gemini`, `Claude`, `OpenAI/GPT`, `OpenRouter`, **`Cerebras`**, `Ollama`, `POST /api/multi-ai/ask`) | `core/multi_ai.py`, `core/llm.py`, `ui/server.py`, `skills/builtin/brain_chat_skill.py`, `core/connections_manager.py` | **Parcial** | `test_v10_mega_upgrade.py:134` | Execução paralela e consenso funcionam com mocks, porém: (a) **Cerebras** está configurado no `config.json`/`core/llm.py`, mas **ausente da aba CONEXÕES** (`CONNECTOR_CATALOG` tem 21 itens sem Cerebras) e sem testes dedicados; (b) `core/multi_ai.py` **não aplica o filtro de PII** antes de enviar prompts à nuvem. |
| **Timbre Natural, `AudioGate`, Duas Palmas `1000–4000 Hz` + Normalização Bíblica** | `voice/audio_gate.py`, `voice/clap_detector.py`, `voice/speech_prep.py`, `voice/engines.py`, `core/prompts.py` | **Implementado** | `test_audiogate_fast_llm_native_os_and_drive_d.py:51,86,125`, `test_v9_bloco1_critical_fixes.py:59,106`, `test_pdf_hud_and_voice.py:92,106` | Coberto por testes unitários (sem áudio real de hardware). |
| **HQ Isométrico 6 Andares com "24+" / "22+" agentes especializados, Tela Cheia (`F`/`ESC`), Quadro de Fluxos, Comms Dock e Maestri** | `integrations/agents/factory.py:446-698`, `integrations/agents/office.py`, `integrations/maestri/bridge.py`, `ui/static/js/office_iso.js`, `ui/static/index.html` | **Parcial** | `test_v10_mega_upgrade.py:163`, `test_v8_1_hq_fullscreen.py:49,83` | Implementado nos 6 andares, mas a contagem está inconsistente: README cita `"24+"` (L3, L66) e `"22+"` (L23, L145), `index.html` cita `"20+"`, enquanto `DEFAULT_BLUEPRINTS` contém **29 agentes built-in** (24 principais + 5 aliases legados: `pesquisador`, `engenheiro`, `organizador`, `afiliados`, `operacoes`). |
| **Modo Deus com Globo 3D local (CSP-safe), 3 Pilares (Dallas/TX, Brasil, Mundo), Glassmorphism e pausa de animações** | `ui/static/js/gods_eye_globe.js`, `ui/static/css/glassmorphism_v10.css`, `sensors/gods_eye.py`, `ui/static/app.js` | **Implementado** | `test_v10_mega_upgrade.py:198`, `test_v9_bloco2_supermodules.py:146`, `test_v9_bloco1_critical_fixes.py:249`, `test_gods_eye_local_first_and_health.py:314` | Implementado com assets locais e pausa por `visibilitychange`. |
| **Aba CONEXÕES Plug-and-Play (21 conectores) + Segurança Fortress (`127.0.0.1`, token 256-bit, mascaramento, escrita atômica `.env`, Testar Conexão)** | `core/connections_manager.py`, `ui/static/js/connections_v10.js`, `ui/server.py`, `core/security.py` | **Parcial** | `test_v10_mega_upgrade.py:198`, `test_security_fortress_bible_vision_and_memory.py:215` *(risco)* | Os 21 conectores existem (sem Cerebras), `POST` exige token e mascara credenciais; **porém `GET /api/connections`, demais `GET`s sensíveis e SSE `/api/events` NÃO exigem token nem validam `Origin`**. |
| **OpenJarvis Core (`Conductor DAG`, `AgentLoopGuard` `< 0.2ms`, `OpenJarvisTraceStore` FTS5, catálogo `agentskills.io` `SKILL.md`)** | `integrations/openjarvis/{adapter,loop_guard,telemetry,skill_catalog}.py`, `skills/openjarvis/local-first-audit/SKILL.md` | **Parcial** | `test_openjarvis_openultron_fusion.py:34` | LoopGuard, TraceStore FTS5, catálogo `SKILL.md` e Conductor existem; porém: (a) afirmação `< 0.2ms` não tem benchmark; (b) `telemetry.py:164-165` usa apenas `redact_secrets` (sem scrubber PII OWASP LLM02); (c) `SKILL.md:13` ainda referencia `llama-3.1-8b-instant`. |
| **OpenUltron Engine — Pilot UIA-First + Kill-Switch + bloqueio bancos/cofres + confirmação 2 etapas** | `integrations/openultron/{pilot,adapter}.py`, `skills/builtin/fusion_engines_skill.py`, `core/permissions.py` | **Parcial** | `test_openjarvis_openultron_fusion.py:121` | **Não há automação UIA nem cliques/teclagem reais no Pilot:** `integrations/openultron/pilot.py:465-482` executa `open` via `pc_controller`, `say/done`, `wait`, e apenas retorna string simulada `"Despachado com segurança"` para `click`/`type`/`press`. Além disso, com `pilot_require_confirmation=false` + `execution_mode="direct"` (`config.json:45`), a confirmação em 2 etapas pode ser pulada. |
| **OpenUltron Engine — Escudo PII OWASP LLM02 antes de chamadas à nuvem** | `integrations/openultron/privacy_guard.py`, `skills/builtin/brain_chat_skill.py:177`, `skills/builtin/fusion_engines_skill.py:269` | **Parcial** | `test_openjarvis_openultron_fusion.py:121` | **Brecha séria:** `scrub_outbound()` só roda em `brain_chat_skill.py:177` (prompt do usuário), no comando manual `ultron privacidade` e no `pilot.py`. **Não é aplicado** em `core/multi_ai.py`, chamadas diretas em `core/llm.py` (incluindo visão/agentes/OpenJarvis), logs (`core/logging_config.py`) nem traces (`integrations/openjarvis/telemetry.py`). |
| **OpenUltron Engine — Rotinas de Voz Zero-LLM (`< 0.2ms`)** | `integrations/openultron/routines.py`, `core/orchestrator.py:404-419` | **Parcial** | `test_openjarvis_openultron_fusion.py:121` | Motor de rotinas funciona e registra cada passo via `handle_input`; métrica `< 0.2ms` não tem benchmark medido. |
| **Flags CLI do `README.md`** (`--doctor`, `--hud --native --claps`, `--island`, `--hud --native --widget`, `--daemon --native`, `--telegram`, `--install-boot`, `--uninstall-boot`, `--no-browser`, `--hud-port`, `--dry-run-pc`) | `main.py:67-276`, `core/daemon.py` | **Parcial** | Nenhum teste unitário para `main.py`! | 1) **Zero cobertura de testes em `main.py`**; 2) `--widget`/`--native`/`--claps`/`--no-browser`/`--hud-port` sem `--hud`/`--island`/`--daemon` são silenciosamente ignoradas; 3) `--cmd ""` ou `--cmd` com `--hud`/`--daemon`/`--telegram` não dão erro; 4) `--install-boot` e `--uninstall-boot` aceitam ambas juntas e **ignoram `--dry-run-pc`**; 5) `--telegram` sem env vars falha com traceback em modo solo e é silenciado em `--daemon --telegram` / `--hud --telegram`. |
| **Exemplos `--cmd` do `README.md` (12 comandos)** | `main.py:265-268`, `skills/builtin/*`, `integrations/*` | **Parcial** | Indireto em testes de skills (nenhum teste via `main.py`) | 1) `pilot abrir calculadora` via `--cmd` só imprime pedido de confirmação e encerra o processo perdendo o estado pendente; 2) `blue team portas` lê conexões reais do PC (`psutil.net_connections`); 3) `comparar versoes Mateus 12:10` consulta rede se não estiver em cache; 4) `multi ia ...` requer chaves de nuvem. |
| **Docker Compose opcional (`--profile local-llm` / `--profile whatsapp`)** | `docker-compose.yml` | **Implementado** | Nenhum | Arquivo presente com perfis `local-llm` (Ollama) e `whatsapp` (Evolution API); requer Docker local (não executado na Fase 0). |

---

## 3. Respostas Objetivas às 5 Perguntas da Fase 0 (com Arquivo e Linha)

### 3.1 Quais IDs de modelo estão configurados?

#### A. Em `config.json` (fonte principal declarada)
| Chave em `config.json` | Linha | ID configurado | Observação |
| :--- | :---: | :--- | :--- |
| `llm.model` | `config.json:17` | `"openai/gpt-oss-120b"` | Groq principal |
| `llm.fast_model` | `config.json:18` | `"llama-3.1-8b-instant"` | **Desligado na Groq** (substituir na Fase 1 por `openai/gpt-oss-20b` com `reasoning_effort="low"`) |
| `llm.gemini_model` | `config.json:24` | `"gemini-3.5-flash-lite"` | **ID inválido/não-oficial** (trocar na Fase 1 após consulta à doc oficial Gemini) |
| `llm.claude_model` | `config.json:25` | `"claude-3-5-haiku-latest"` | Anthropic |
| `llm.openai_model` | `config.json:26` | `"gpt-4o-mini"` | OpenAI |
| `llm.openrouter_model` | `config.json:27` | `"openrouter/free"` | OpenRouter |
| `llm.cerebras_model` | `config.json:28` | `"llama-3.3-70b"` | Cerebras (ausente da aba CONEXÕES) |
| `llm.ollama_model` | `config.json:30` | `"llama3.2"` | Ollama (nuvem/remoto) |
| `llm.local_ollama_model` | `config.json:33` | `"llama3.2"` | Ollama local |
| `voice.whisper_local_model` | `config.json:236` | `"base"` | Faster-Whisper local |
| `voice.edge_tts_voice` | `config.json:237` | `"pt-BR-AntonioNeural"` | Edge-TTS |
| `voice.elevenlabs_model_id` | `config.json:240` | `"eleven_multilingual_v2"` | ElevenLabs |
| `openultron.nvidia_model` | `config.json:316` | `"nvidia/nemotron-3.5-lightning-30b-a3b"` | OpenUltron/NVIDIA |

#### B. IDs hardcoded / duplicados FORA de `config.json` (violando "IDs só no `config.json`")
- `core/config.py:109-137` (`LLMConfig` defaults): `openai/gpt-oss-120b`, `llama-3.1-8b-instant`, `gemini-3.5-flash-lite`, `claude-3-5-haiku-latest`, `gpt-4o-mini`, `openrouter/free`, `llama-3.3-70b`, `llama3.2`.
- `core/config.py:233,234,238` (`VoiceConfig` defaults) e `core/config.py:353` (`OpenUltronSettings.nvidia_model`).
- `core/config.py:475,493-494,528-529,548,550,553,558,566,893,896,907,1123` (fallbacks no `load_config()`, incluindo `"gpt-oss:20b"` na L475 se `ollama_api_keys` existir).
- `core/llm.py:504,512` (`GeminiLLMClient` default): **`"gemini-2.5-flash"`** (e `thinkingConfig: {"thinkingBudget": 0}` em `core/llm.py:626,797`).
- `core/llm.py:1016,1025` (`AnthropicLLMClient` default): `"claude-3-5-haiku-latest"`.
- `core/llm.py:1754-1755` (`MultiProviderLLMRouter.analyze_image` hardcoded): `"meta-llama/llama-4-scout-17b-16e-instruct"` (Groq Vision) e `"google/gemini-2.0-flash-exp:free"` (OpenRouter Vision).
- `core/connections_manager.py:55-56,68,80,92,104,116`: defaults duplicados para Groq, Gemini, Claude, OpenAI, OpenRouter e Ollama (e Cerebras ausente).
- `core/setup_connectors.py:125`: `"LOCAL_OLLAMA_MODEL=llama3.2"`.
- `integrations/openultron/adapter.py:32`: `nvidia_model = "nvidia/nemotron-3.5-lightning-30b-a3b"`.
- `voice/engines.py:184,189,334-335,642`: `"eleven_multilingual_v2"`, `"pt-BR-AntonioNeural"`, **`"whisper-large-v3-turbo"`** (Groq Whisper hardcoded).
- `skills/builtin/brain_chat_skill.py:143`: fallback `'llama3.2'`.
- `skills/openjarvis/local-first-audit/SKILL.md:13`: cita `llama-3.1-8b-instant`.
- `.env.example:33-34,43,47,51,56,61,67,73,106,110,116,237`: repete todos os IDs acima.

---

### 3.2 Como o servidor HTTP valida `Host`, `Origin` e token?

Implementado em `core/security.py` (`HUDRequestSecurityGuard`) e aplicado em `ui/server.py` (`HUDRequestHandler`):

1. **`Host` (proteção anti-DNS-Rebinding):**
   - `core/security.py:293-308` (`validate_host_header`): rejeita `Host` vazio ou contendo espaços/`/`/`\`/`@`; aceita apenas `host_part in {"127.0.0.1", "localhost", self._bind_host.lower()}` com porta exatamente igual a `active_port` (sem porta só aceita se `active_port in {80, 443}`).
   - Em `ui/server.py:92-95`, `0.0.0.0`/`::`/`*` sofrem fallback para `127.0.0.1`, a menos que `JARVIS_ALLOW_LAN_BIND` seja verdadeiro — porém `self._bind_host.lower()` entra na allowlist em `core/security.py:300`, permitindo hosts além de `127.0.0.1`/`localhost` caso `ui.host` seja configurado de outra forma.
   - Aplicado em `GET` via `_guard_host_and_rate()` (`ui/server.py:461-475`, chamado em `do_GET` na linha `503`) e em `POST`/`DELETE` via `_guard_post_security()` (`ui/server.py:477-500` → `core/security.py:345-376`).

2. **`Origin` / `Referer` / `Sec-Fetch-Site`:**
   - `core/security.py:310-332` (`validate_browser_origin`): bloqueia `Sec-Fetch-Site` em `{"cross-site", "same-site"}`; se `Origin` ou `Referer` estiverem presentes, exige esquema `http`/`https`, hostname em `{"127.0.0.1", "localhost", self._bind_host.lower()}` e porta igual a `active_port`.
   - **Brecha crítica:** `validate_browser_origin` é chamado **apenas** em `validate_mutating_request()` (`POST` em `ui/server.py:870+` e `DELETE` em `ui/server.py:1965-1966`). **Nenhum `GET` nem o SSE `/api/events` valida `Origin`, `Referer` ou `Sec-Fetch-Site`** (`ui/server.py:502-866`).

3. **Token de sessão (`X-Jarvis-Token` / cookie `jarvis_sid`):**
   - Gerado por sessão com `secrets.token_urlsafe(32)` em `core/security.py:258`.
   - Entregue no `GET /` / `/index.html` (`ui/server.py:507-520`) via `<meta name="jarvis-csrf-token">` e `Set-Cookie: jarvis_sid=<token>; HttpOnly; SameSite=Strict; Path=/`.
   - Verificado com `hmac.compare_digest` em `core/security.py:334-343` (`verify_session_token`).
   - **Brecha crítica:** o token **só é exigido em `POST` e `DELETE`** (`core/security.py:372-374`). **Todos os `GET`s sensíveis e o stream SSE são abertos sem token**, incluindo:
     - `GET /api/status` (`ui/server.py:533`)
     - `GET /api/doctor` (`ui/server.py:537`)
     - `GET /api/office/artifact` (`ui/server.py:585` — lê prévias de arquivos)
     - `GET /api/reminders` (`ui/server.py:599`)
     - `GET /api/briefing?private=1` (`ui/server.py:666-674` — **expõe observações privadas e e-mails**)
     - `GET /api/connections` (`ui/server.py:695`)
     - `GET /api/history` (`ui/server.py:726` — **histórico completo de conversas**)
     - `GET /api/workspaces/status` (`ui/server.py:767` — **lê briefings em `data/briefings/*.md`**)
     - `GET /api/cyber/status` (`ui/server.py:803`)
     - `GET /api/events` (`ui/server.py:830-866` — **SSE em tempo real expondo tokens LLM, transcrições e respostas sem autenticação**)

---

### 3.3 O que o Telegram pode acionar?

- Em `integrations/channels/telegram_bot.py:104-118`, após validar apenas se `chat_id` (e `sender_id` em grupos) está em `TELEGRAM_ALLOWED_CHAT_IDS` (`telegram_bot.py:37-46`), o bot encaminha o texto diretamente para `on_message(text, ChannelType.TELEGRAM, f"tg_{sender_id}")`, que aponta para `orchestrator.handle_input` (`main.py:241,250`; `core/daemon.py:187`).
- Em todo o código de `core/`, a **única** verificação de `ChannelType.TELEGRAM` está em `core/orchestrator.py:610`, apenas para não reproduzir TTS no alto-falante local do PC.
- `orchestrator.handle_input()` (`core/orchestrator.py:324-466`) **não bloqueia nenhuma skill, ferramenta nem rotina para canais remotos**.
- **Consequência prática:** qualquer mensagem de chat autorizado no Telegram pode acionar **todo o sistema local**, incluindo:
  1. **Controle total do PC (`PCControlSkill`, `integrations/windows/pc_controller.py`)** — abrir apps/URLs, listar/ler/criar/mover/apagar arquivos em todo o disco (`config.json:46` define `"full_filesystem_access": true`), **executar comandos PowerShell arbitrários (`pc_controller.py:354-392`), encerrar processos, esvaziar lixeira, reiniciar/desligar o Windows — e SEM pedir confirmação em 2 etapas**, porque `config.json:45` está com `"execution_mode": "direct"` (`core/permissions.py:163-164,182-186`).
  2. **OpenUltron Pilot (`skills/builtin/fusion_engines_skill.py:276-287`)** — cria um `PendingConfirmation` associado ao próprio `user_id = f"tg_{sender_id}"` (`core/orchestrator.py:451-455`) e **pode ser confirmado respondendo `"sim"` pelo próprio Telegram**, sem nenhuma aprovação local.
  3. **Function Calling via LLM (`BrainChatSkill` + `core/tools.py`)** — acesso às tools locais registradas.
  4. **MausBot, Polyglot / Auto-Evolução, Agentes HQ, E-mail e WhatsApp** — todos acessíveis e auto-confirmáveis pelo próprio chat do Telegram.
- **Observação adicional:** `TelegramBotChannel.is_configured()` (`telegram_bot.py:33-35`) verifica apenas `telegram_bot_token` e não exige `telegram_allowed_chat_ids` preenchido no startup (embora `is_chat_authorized` bloqueie tudo se a whitelist estiver vazia).

---

### 3.4 Como a confirmação do Pilot funciona com `--cmd`?

Fluxo exato:
1. `main.py:265-268`: `--cmd` executa uma única chamada `orchestrator.handle_input(args.cmd, channel=ChannelType.TERMINAL)` (usando `user_id="local_user"` por padrão) e encerra o processo no `finally: orchestrator.shutdown()` (`main.py:271-274`).
2. `skills/builtin/fusion_engines_skill.py:276-287` invoca `ou.request_pilot_task(goal, user_id=uid, channel=ch)` → `OpenUltronPilotEngine.request_execution()` (`integrations/openultron/pilot.py:372-432`).
3. Em `integrations/openultron/pilot.py:358-360`:
   ```python
   needs_confirm = self._require_confirmation or any_risky or any(
       c.verb in {"click", "point", "type", "press"} for c in commands
   )
   ```
   E em `integrations/openultron/pilot.py:408-409`:
   ```python
   policy_needs_confirm = self._permissions.requires_confirmation_for("run_routine", default_in_safe=True)
   needs_confirm = bool(plan.requires_confirmation or policy_needs_confirm)
   ```
4. **Dois comportamentos problemáticos identificados:**
   - **Cenário A — com `config.json:310` atual (`"pilot_require_confirmation": true`):** `request_execution()` retorna `ActionResult(..., requires_confirmation=True, pending_confirmation=pending)` (`pilot.py:415-431`). O `orchestrator` salva o `PendingConfirmation` **apenas em memória** em `self._pending_confirmations["local_user"]` (`core/orchestrator.py:451-455`), imprime `"Confirme com 'sim' para executar ou 'cancelar' para abortar."` e **`main.py` encerra o processo imediatamente**, descartando o `PendingConfirmation`. Uma chamada posterior `python main.py --cmd "sim"` inicia um novo processo sem estado pendente e nunca confirma a ação.
   - **Cenário B — se `openultron.pilot_require_confirmation` for `false` (via `config.json` ou `OPENULTRON_PILOT_CONFIRMATION=false`):** como `config.json:45` está em `"execution_mode": "direct"`, `self._permissions.requires_confirmation_for("run_routine")` retorna **`False`** (`core/permissions.py:182-186`). Assim, um comando como `python main.py --cmd "pilot abrir calculadora"` (cujo plano contém apenas `open` + `done`, sem verbos `click/type/press`) **pula integralmente a confirmação em duas etapas e executa imediatamente** (`pilot.py:432`). O mesmo contorno da confirmação ocorre em `WindowsPCController` para `delete_file`, `move_files`, `run_system_command` (PowerShell), `terminate_process`, `empty_recycle_bin`, `restart_pc` e `shutdown_pc` enquanto `execution_mode="direct"`.

---

### 3.5 `daemon.run()` inicia o Telegram?

**Sim, condicionalmente** — somente quando o usuário passa `--telegram` junto com `--daemon` **e** `TELEGRAM_BOT_TOKEN` está definido:

1. `main.py:224-237`: quando `args.daemon` é verdadeiro, chama `build_ui(orchestrator, hud_port=args.hud_port, with_daemon=True, with_telegram=args.telegram)`.
2. `core/bootstrap.py:463-478`: `build_ui()` instancia `TelegramBotChannel(orchestrator.config.integrations)` se `with_telegram=True` e o injeta em `JarvisResidentDaemon(..., telegram_bot=telegram_bot)`.
3. `core/daemon.py:186-187`: dentro de `JarvisResidentDaemon.run()`:
   ```python
   # 3) Inicia bot Telegram opcional em background
   if self._telegram is not None and self._telegram.is_configured():
       self._telegram.start_background(self._orch.handle_input)
   ```
4. **Falhas associadas encontradas:**
   - Se o usuário rodar `python main.py --daemon --telegram` sem `TELEGRAM_BOT_TOKEN`, `daemon.run()` ignora silenciosamente sem erro nem retorno `1`.
   - Se `TELEGRAM_BOT_TOKEN` estiver definido mas `TELEGRAM_ALLOWED_CHAT_IDS` estiver vazio, `is_configured()` (`telegram_bot.py:33-35`) retorna `True` e inicia o long-polling mesmo sem nenhum chat autorizado, sem avisar nem falhar.
   - Em `main.py:271-274`, o `finally:` executa `telegram_bot.stop()` antes de `orchestrator.shutdown()` sem `try/except`: se `telegram_bot.stop()` lançar exceção, `orchestrator.shutdown()` não é executado.
