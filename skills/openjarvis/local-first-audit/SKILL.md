---
name: local-first-audit
description: Auditoria rápida local-first de eficiência, custo e latência no padrão OpenJarvis.
version: 1.0.0
license: Apache-2.0
tags: [local-first, telemetry, efficiency, openjarvis]
required_capabilities: [telemetry:read]
---

<!-- SPDX-License-Identifier: Apache-2.0 | Adapted from OpenJarvis (https://github.com/open-jarvis/OpenJarvis) for J.A.R.V.I.S. (2026) -->

# Local-First Efficiency Audit

Use esta skill declarativa para avaliar se a tarefa deve rodar no modelo local/rápido ou escalar para consenso Multi-IA na nuvem.

1. Priorize modelos locais (`ollama`) ou o modelo rápido configurado em `config.json` (`llm.fast_model`) para consultas rotineiras.
2. Ative o Modo Sagaz ou o Conductor DAG apenas quando houver múltiplas etapas dependentes ou necessidade de revisão cruzada.
3. Registre latência, estimativa de tokens e economia de cota no TraceStore SQLite FTS5.
