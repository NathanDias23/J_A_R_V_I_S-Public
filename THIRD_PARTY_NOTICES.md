# Avisos de Terceiros e Conformidade Apache License 2.0

Este documento inventaria **todos os arquivos e trechos** deste repositório que são derivados, adaptados ou inspirados diretamente pelos projetos de código aberto **OpenJarvis** e **OpenUltron**, ambos distribuídos sob a **Apache License, Version 2.0**, em cumprimento integral à **Seção 4** da licença ([LICENSE](LICENSE) e [NOTICE](NOTICE)).

---

## 1. Projetos Upstream (Apache License 2.0)

| Projeto | Repositório Oficial | Autoria / Afiliação | Licença Upstream |
| :--- | :--- | :--- | :--- |
| **OpenJarvis** | https://github.com/open-jarvis/OpenJarvis | Stanford Scaling Intelligence Lab & Hazy Research (OpenJarvis Contributors) | Apache License, Version 2.0 |
| **OpenUltron** | https://github.com/codeWithNitish01/OpenUltron | OpenUltron Contributors *(derivado do OpenJarvis)* | Apache License, Version 2.0 |

---

## 2. Inventário Completo de Arquivos Derivados ou Adaptados

### 2.1 Módulos derivados / adaptados do **OpenJarvis**

| Arquivo no J.A.R.V.I.S. | Componentes / Trechos Derivados | Modificações Aplicadas no J.A.R.V.I.S. (Apache 2.0 §4(b)) |
| :--- | :--- | :--- |
| [integrations/openjarvis/\_\_init\_\_.py](integrations/openjarvis/__init__.py) | Fachada de exportação do adaptador OpenJarvis Core | Empacotamento modular próprio e aviso de licença/modificação adicionado. |
| [integrations/openjarvis/loop_guard.py](integrations/openjarvis/loop_guard.py) | `LoopGuardConfig`, `LoopVerdict`, `AgentLoopGuard` (detecção de chamadas idênticas SHA-256, `poll_tool_budget`, detecção de ciclos ping-pong `A-B-A-B` / `A-B-C-A-B-C`, `warn_before_block`, compressão de contexto em 4 estágios) | Reimplementado em Python stdlib sem dependências externas; adaptado para o formato de mensagens e orquestração do J.A.R.V.I.S. |
| [integrations/openjarvis/telemetry.py](integrations/openjarvis/telemetry.py) | `TraceRecord`, `EfficiencySnapshot`, `OpenJarvisTraceStore` (SQLite WAL + FTS5 com triggers sync INSERT/DELETE/UPDATE e métricas estilo *Intelligence-per-Watt*) | Reimplementado com abertura preguiçosa (Lazy Init) e endurecido na Fase 3 para aplicar `redact_pii_and_secrets()` (OWASP LLM02) em `query`, `result_preview` e `metadata` antes de persistir. |
| [integrations/openjarvis/skill_catalog.py](integrations/openjarvis/skill_catalog.py) | `AgentSkillManifest`, `OpenSkillCatalog` (descoberta de skills declarativas `SKILL.md` / `.toml` no padrão `agentskills.io`) | Parser frontmatter 100% stdlib (sem exigir PyYAML) + integração com `detect_prompt_injection()` da camada Fortress antes de expor skills ao agente. |
| [integrations/openjarvis/adapter.py](integrations/openjarvis/adapter.py) | `OPENJARVIS_PRESETS`, `OpenJarvisConfig`, `OpenJarvisAdapter` (Conductor DAG local-first e sondagem de motores locais Ollama/vLLM/llama.cpp/LM Studio) | Integrado ao `MultiProviderLLMRouter` e `AuditLogger` SHA-256 do J.A.R.V.I.S., com restrição estrita a endereços loopback (`127.0.0.1` / `localhost` / `::1`). |
| [skills/openjarvis/local-first-audit/SKILL.md](skills/openjarvis/local-first-audit/SKILL.md) | Manifesto declarativo `SKILL.md` no padrão OpenJarvis/`agentskills.io` | Reescrito em PT-BR para referenciar `config.json` (`llm.fast_model`) e remover menção ao modelo descontinuado `llama-3.1-8b-instant` e latências não medidas. |

### 2.2 Módulos derivados / adaptados do **OpenUltron**

| Arquivo no J.A.R.V.I.S. | Componentes / Trechos Derivados | Modificações Aplicadas no J.A.R.V.I.S. (Apache 2.0 §4(b)) |
| :--- | :--- | :--- |
| [integrations/openultron/\_\_init\_\_.py](integrations/openultron/__init__.py) | Fachada de exportação do adaptador OpenUltron Engine | Empacotamento modular próprio e aviso de licença/modificação adicionado. |
| [integrations/openultron/pilot.py](integrations/openultron/pilot.py) | `PilotCommand`, `PilotPlanResult`, `parse_pilot_line`, `PilotKillSwitch`, `UltronPilotEngine` (micro-DSL 1-por-linha `open`/`click`/`point`/`type`/`press`/`scroll`/`wait`/`say`/`done`, Kill-Switch Windows `Esc` 2× ou movimento do mouse > 40px, bloqueio de janelas bancárias/cofres OWASP LLM06) | Reimplementado em stdlib (`ctypes` lazy); acoplado à `PermissionPolicy` (confirmação em 2 etapas intransponível, inclusive em `--cmd`) e `AuditLogger` SHA-256; verbos `click`/`point`/`type`/`press` mantidos em simulação segura. |
| [integrations/openultron/privacy_guard.py](integrations/openultron/privacy_guard.py) | `scrub_sensitive_data`, `is_sensitive_window`, validação Luhn de cartões, detecção de OTP/2FA, chaves de API (`nvapi-`, GitHub, AWS, Google, Slack, Telegram, JWT, chaves privadas), headers `Authorization`/`Cookie` e lista de janelas sensíveis (OWASP LLM02) | Expandido na Fase 3 com detectores adicionais (`csk-` Cerebras, CPF formatado/rotulado, telefones rotulados) e acoplado como filtro universal via `core/security.py` em todas as chamadas de nuvem (inclusive Multi-IA), logs e traces. |
| [integrations/openultron/routines.py](integrations/openultron/routines.py) | `VoiceRoutine`, `VoiceRoutineStore` (rotinas de voz personalizadas Zero-LLM com persistência JSON) | Integrado ao `JarvisOrchestrator` com bloqueio em canais remotos e execução passo a passo auditada via `handle_input()`. |
| [integrations/openultron/adapter.py](integrations/openultron/adapter.py) | `OpenUltronConfig`, `OpenUltronAdapter` (orquestração unificada de Pilot, Privacy Guard, Rotinas, OmniRoute loopback e NVIDIA NIM) | Loopback estrito no `omniroute_url`, IDs de modelo resolvidos exclusivamente via `config.json` (`get_default_model_id`), auditoria SHA-256 em liga/desliga e remoção de hardcodes. |

### 2.3 Integração e Adaptação em Arquivos do Núcleo do J.A.R.V.I.S.

Os arquivos abaixo pertencem originalmente ao J.A.R.V.I.S., mas incorporam pontos de acoplamento ou conceitos adaptados do OpenJarvis / OpenUltron:

| Arquivo | Trechos / Linhas Envolvidas | Origem / Relação |
| :--- | :--- | :--- |
| [skills/builtin/fusion_engines_skill.py](skills/builtin/fusion_engines_skill.py) | Arquivo inteiro (`FusionEnginesSkill`) | Skill de comando unificada para OpenJarvis Core e OpenUltron Engine (inclui aviso Apache 2.0). |
| [core/config.py](core/config.py) | `OpenJarvisSettings`, `OpenUltronSettings` e carregamento no `load_config()` | Configurações tipadas dos dois adaptadores. |
| [core/bootstrap.py](core/bootstrap.py) | Instanciação lazy de `OpenJarvisAdapter` e `OpenUltronAdapter` em `build_integrations()` | Composition root modular. |
| [core/security.py](core/security.py) | `redact_pii_and_secrets()` delegando para `integrations.openultron.privacy_guard.scrub_sensitive_data()` | Filtro universal de PII OWASP LLM02 em nuvem, logs e traces. |
| [core/orchestrator.py](core/orchestrator.py) | Despacho de `openultron.try_run_voice_routine()`, bloqueio de canais remotos para Pilot/rotinas e confirmação em 2 etapas | Integração segura no loop principal do orquestrador. |
| [core/connections_manager.py](core/connections_manager.py) | Cartões `openjarvis_core` e `openultron_engine` em `CONNECTOR_CATALOG`, `save_connection()`, `disconnect()` e `test_connection()` | Gestão via aba CONEXÕES com loopback estrito. |
| [core/doctor.py](core/doctor.py) | `JarvisDoctor` (conceito de comando `doctor` inspirado no OpenJarvis + método `_check_fusion_engines()`) | Diagnóstico de ambiente e dos adaptadores. |
| [integrations/agents/factory.py](integrations/agents/factory.py) | Blueprints `openjarvis_core` (2F) e `openultron_pilot` (1F) em `DEFAULT_BLUEPRINTS` | Representação dos dois motores no HQ 6 Andares. |
| [integrations/agents/office.py](integrations/agents/office.py) | Posições das mesas de `openjarvis_core` e `openultron_pilot` no mapa do HQ | Visualização isométrica. |
| [ui/server.py](ui/server.py) | Endpoint autenticado `GET /api/fusion/status` e resumo de conectores | Telemetria local no HUD. |
| [config.json](config.json) | Seções `"openjarvis"` e `"openultron"` | Chaves liga/desliga e ID de modelo NVIDIA NIM. |
| [tests/test_openjarvis_openultron_fusion.py](tests/test_openjarvis_openultron_fusion.py) | Suíte de validação de `AgentLoopGuard`, `OpenJarvisTraceStore`, `OpenSkillCatalog`, `privacy_guard`, `pilot` e `routines` | Cobertura automatizada dos adaptadores. |

---

## 3. Checklist de Conformidade Apache License 2.0 (Seção 4)

- **§4(a) Cópia integral da licença:** incluída em [LICENSE](LICENSE) na raiz do repositório e referenciada em [pyproject.toml](pyproject.toml).
- **§4(b) Avisos proeminentes de modificação:** cabeçalhos SPDX + aviso explícito de origem e modificação presentes em todos os arquivos derivados sob `integrations/openjarvis/`, `integrations/openultron/`, `skills/openjarvis/` e `skills/builtin/fusion_engines_skill.py`.
- **§4(c) Preservação de créditos e atribuições:** autoria e repositórios oficiais de **OpenJarvis** (Stanford Scaling Intelligence Lab / Hazy Research) e **OpenUltron** preservados em [NOTICE](NOTICE) e neste documento.
- **§4(d) Arquivo `NOTICE` legível:** incluído em [NOTICE](NOTICE) na raiz do repositório e listado em `license-files` no [pyproject.toml](pyproject.toml).
