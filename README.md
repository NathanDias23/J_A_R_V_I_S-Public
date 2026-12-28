# J.A.R.V.I.S. v10.1.0

Assistente pessoal modular para Windows em Python com CLI, **Neural HUD 3D**, roteamento **Multi-IA** (Groq, Google Gemini, NVIDIA NIM, Claude, OpenAI, OpenRouter, **Cerebras** e Ollama local), **HQ Isométrico de 6 Andares (29 agentes built-in)**, **Modo Deus com Globo 3D**, **22 conectores** na aba **CONEXÕES** e motores plugáveis **OpenJarvis Core** e **OpenUltron Engine** sob blindagem local **Fortress**.

> A versão oficial tem fonte única em [pyproject.toml](pyproject.toml) (`core/version.py`).
> Detalhes de arquitetura, módulos, segurança e roteiro completo ficam em [docs/ARQUITETURA.md](docs/ARQUITETURA.md) e [docs/GUIA_USO.md](docs/GUIA_USO.md). Histórico completo em [CHANGELOG.md](CHANGELOG.md).

---

## Início Rápido

### 1. Instalar dependências

Com **uv** (recomendado — usa [pyproject.toml](pyproject.toml) e [uv.lock](uv.lock)):

```powershell
uv sync --frozen --group dev
```

Ou com ambiente virtual `.venv` e `pip` (instala apenas as 9 dependências diretas essenciais):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
# Extras opcionais (pywebview, openwakeword, faster-whisper, opencv/mediapipe):
pip install -r requirements-optional.txt
```

### 2. Configurar ambiente

```powershell
Copy-Item .env.example .env
```

Preencha suas chaves no `.env` local (ou pela aba **CONEXÕES** no HUD). Todos os IDs de modelo ficam centralizados em [config.json](config.json).

### 3. Diagnosticar e executar

```powershell
# Diagnóstico do ambiente e validação dos modelos configurados
python main.py --doctor

# Versão atual (fonte única em pyproject.toml)
python main.py --version

# Neural HUD 3D em janela nativa + detector de duas palmas
python main.py --hud --native --claps

# Modos alternativos (use --dry-run-pc para simular ações no PC sem efeito real)
python main.py --hud --no-browser --dry-run-pc
python main.py --island
python main.py --hud --native --widget
python main.py --daemon --native

# Atalhos 1-clique no Windows (detectam e usam .venv automaticamente)
.\scripts\Abrir_JARVIS_HUD.bat
.\scripts\Abrir_JARVIS_Ilha.bat
.\scripts\Abrir_JARVIS_Daemon.bat
```

### 4. Comandos rápidos via `--cmd`

```powershell
python main.py --cmd "status multi ia"
python main.py --cmd "multi ia compare Python e TypeScript para automação"
python main.py --cmd "status openjarvis"
python main.py --cmd "openjarvis planejar pipeline local-first de monitoramento"
python main.py --cmd "status openultron"
python main.py --cmd "ultron privacidade meu otp e 482913"
python main.py --cmd "pilot abrir calculadora"
python main.py --cmd "criar rotina ultron modo foco = status openjarvis; status openultron"
python main.py --cmd "modo sagaz"
python main.py --cmd "listar agentes"
python main.py --cmd "comparar versoes Mateus 12:10"
python main.py --cmd "blue team portas"
```

> **Segurança:** ações sensíveis (como `pilot ...`, arquivos e comandos de sistema) sempre exigem confirmação em 2 etapas — inclusive via `--cmd`, onde retornam a solicitação pendente sem executar. Canais remotos (como `--telegram`) negam Pilot, arquivos e ações de PC por padrão até aprovação local explícita.

### 5. Recursos Recentes do Neural HUD 3D (Atalhos & Modos)

- **Paleta de Comandos (`Ctrl+K`):** abre busca rápida pelo teclado para trocar abas, navegar pelos andares `1F`–`6F` do HQ, rodar o Doctor ou enviar comandos (`↑↓`, `Enter`, `Esc`).
- **Modo Demonstração de Estados:** com o HUD ativo, acesse `http://127.0.0.1:8765/?demo=estados` para testar os 6 estados reativos do núcleo (`Repouso`, `Ouvindo`, `Pensando`, `Falando`, `Executando`, `Erro`) e simular duas palmas sem microfone.
- **Globo 3D Local, Elevador Lateral & Desempenho:** Globo 3D com malha *Natural Earth* e ciclo solar dia/noite (100% offline/sem CDN), elevador lateral do HQ (`1`–`6` e `F` para Tela Cheia), seletor gráfico (`Econômico` / `Equilibrado` / `Máximo` sob `JarvisRAF`) e sons opcionais de interface no menu **Mais ▾**.

---

## Testes, Lint e Medição de Latência

```powershell
# Lint estático (ruff)
ruff check .

# Suíte segura de testes (sem segredos, rede externa ou ações reais no PC)
python scripts/run_safe_tests.py -v

# Medir p50 e p95 reais de primeiro token (TTFT) e primeiro áudio (TTFA) com suas chaves
python scripts/benchmark_latency.py --runs 10 --tts-engine auto

# Validar o benchmark 100% offline (simulado)
python scripts/benchmark_latency.py --dry-run --runs 5
```

> Este projeto não publica números de latência ou consumo de RAM sem medição empírica. Use `scripts/benchmark_latency.py` na sua máquina com suas credenciais para obter `p50` e `p95` reais.

---

## Documentação e Licenças

| Documento | Conteúdo |
| :--- | :--- |
| [docs/ARQUITETURA.md](docs/ARQUITETURA.md) | Arquitetura modular, provedores/modelos, segurança Fortress, 29 agentes built-in, 22 conectores e limitações reais |
| [docs/GUIA_USO.md](docs/GUIA_USO.md) | Flags CLI, validação do HUD, Docker Compose, canais remotos e benchmark TTFT/TTFA |
| [CHANGELOG.md](CHANGELOG.md) | Histórico de versões (`v7.0`–`v10.1.0`) |
| [docs/DIAGNOSTICO.md](docs/DIAGNOSTICO.md) | Diagnóstico técnico inicial da estabilização |
| [docs/PLANO.md](docs/PLANO.md) | Plano de estabilização em 6 fases (Fases 0–5) |
| [LICENSE](LICENSE) | Licença **Apache License 2.0** do J.A.R.V.I.S. |
| [NOTICE](NOTICE) | Aviso oficial Apache 2.0 (atribuição OpenJarvis e OpenUltron) |
| [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) | Inventário completo de arquivos e trechos derivados de OpenJarvis e OpenUltron |
