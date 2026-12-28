# Guia de Uso, CLI, Validação e Benchmark — J.A.R.V.I.S. v10.1.0

---

## 1. Referência de Flags CLI (`main.py`)

| Flag | Comportamento | Observações / Regras |
| :--- | :--- | :--- |
| `--version` | Exibe a versão única (`pyproject.toml`) e encerra | Sempre alinhada a `core/version.py` |
| `--doctor` | Executa diagnóstico completo do ambiente e valida modelos nos provedores | Funciona em modo degradado mesmo com `config.json` quebrado |
| `--hud` | Inicia o servidor web local do Neural HUD 3D em `127.0.0.1` | Abre navegador automaticamente, salvo se `--no-browser` for passado |
| `--island` | Inicia o HUD no modo Ilha Dinâmica flutuante | Compatível com `--no-browser`, `--hud-port`, `--claps`, `--telegram` |
| `--daemon` | Executa o serviço nativo residente (bandeja Windows + HUD + palmas) | Pode combinar com `--native`, `--widget`, `--island`, `--telegram` |
| `--native` | Abre o HUD em janela dedicada (Edge/Chrome `--app`) | Exige `--hud`, `--island` ou `--daemon` |
| `--widget` | Abre o HUD no modo Widget compacto | Exige `--hud`, `--island` ou `--daemon` |
| `--claps` | Ativa o detector acústico de duas palmas (`1000–4000 Hz`) | Exige `--hud`, `--island` ou `--daemon` |
| `--no-browser` | Sobe o servidor HUD sem abrir navegador | Exige `--hud`, `--island` ou `--daemon` |
| `--hud-port PORTA` | Define porta HTTP local (`0`–`65535`, padrão `8765`) | Exige `--hud`, `--island` ou `--daemon` |
| `--telegram` | Inicia o canal Telegram Bot | Exige `TELEGRAM_BOT_TOKEN` **e** `TELEGRAM_ALLOWED_CHAT_IDS` no `.env` (retorna código `1` se ausentes) |
| `--cmd "COMANDO"` | Executa um único comando no terminal e encerra | Não pode ser vazio nem combinado com `--hud`, `--island`, `--daemon` ou `--telegram`; nunca pula confirmação em 2 etapas |
| `--dry-run-pc` | Simula ações no PC (inclusive `--install-boot` / `--uninstall-boot`) sem efeitos reais | Recomendado para testes e validações seguras |
| `--install-boot` / `--uninstall-boot` | Instala ou remove a inicialização automática no Windows | Mutuamente exclusivos; `--uninstall-boot` funciona mesmo com `config.json` quebrado |
| `--setup-connectors` | Assistente interativo de auditoria de conectores (`.env`) | Usa Lazy Init |
| `--auth-google` | Autoriza OAuth2 para Google Drive, Calendar e Gmail | Gera `data/google_token.json` |
| `--config PATH` / `--env PATH` | Usa arquivos `config.json` ou `.env` alternativos | Útil para perfis isolados |
| `--debug` | Exibe logs detalhados também no console | Redação de segredos/PII sempre ativa |

---

## 2. Roteiro de Validação do HUD

1. **Subir em modo seguro (sem alterar o PC real):**
   ```powershell
   python main.py --hud --no-browser --dry-run-pc
   ```
   Abra a URL local exibida no terminal (padrão `http://127.0.0.1:8765`; caso a porta esteja ocupada no Windows, o servidor avança automaticamente para a próxima porta livre).
2. **Núcleo 3D, Modo Rápido vs Modo Sagaz e Multi-IA:**
   - Na aba **NÚCLEO 3D**, confirme o botão **🧠 RÁPIDO** (zero *thinking* por padrão) e envie uma pergunta curta para validar o streaming de tokens.
   - Alterne para **SAGAZ** (ou pergunte *"qual é a verdade sobre..."*) ou acione **⚡ MULTI-IA** para validar o modo analítico/consenso paralelo.
3. **Olho de Deus (Globo 3D):**
   - Na aba **OLHO DE DEUS**, arraste e dê zoom no globo 3D e teste os atalhos **🇺🇸 Dallas/TX**, **🇧🇷 Brasil**, **🛰 ISS** e **↻ Girar 3D**.
4. **HQ 6 Andares (29 agentes built-in):**
   - Na aba **HQ 6 ANDARES**, navegue pelos andares `1F` a `6F` (teclas `1`–`6`), abra **⛶ Tela Cheia (`F` / `ESC`)**, o **Quadro de Fluxos** e o **Comms Dock**.
5. **Aba CONEXÕES (22 conectores):**
   - Na aba **CONEXÕES**, teste e configure conectores (incluindo **Groq**, **Google Gemini**, **Cerebras Inference**, **OpenUltron Engine / NVIDIA NIM**, **GitHub**, **Ollama** e **Google Workspace**) verificando o mascaramento automático de credenciais.

---

## 3. Fluxo Seguro de Canais Remotos (Telegram)

Quando `--telegram` está ativo:
- Apenas chats (e remetentes em grupos) listados em `TELEGRAM_ALLOWED_CHAT_IDS` são aceitos.
- Comandos de leitura/conversa funcionam normalmente (sem reproduzir áudio no PC local).
- Pedidos envolvendo **Pilot, arquivos, ações de PC/PowerShell, MausBot, Polyglot, CyberLab, Spotify ou rotinas** são **bloqueados por padrão** e geram um pedido de aprovação local (`rem-...`).
- Para liberar ou recusar, o usuário deve executar no **terminal local** ou no **HUD autenticado**:
  ```text
  aprovar remoto rem-xxxxxxxx
  negar remoto rem-xxxxxxxx
  ```

---

## 4. Benchmark de Latência (TTFT e TTFA)

O script [scripts/benchmark_latency.py](../scripts/benchmark_latency.py) mede **p50** e **p95** (mais `min`, `max` e `média`) de:
- **Primeiro Token (TTFT):** tempo até o primeiro delta limpo de resposta do LLM (sem blocos de raciocínio).
- **Primeira Sentença:** tempo até o `SentenceStreamBuffer` concluir a primeira frase falável.
- **Primeiro Áudio (TTFA):** tempo até os primeiros bytes de áudio da primeira sentença serem sintetizados pelo motor TTS (em memória, sem reproduzir nos alto-falantes).

### Exemplos de execução

```powershell
# Medição real usando suas chaves do .env e motor TTS automático (1 warmup + 10 rodadas)
python scripts/benchmark_latency.py --runs 10 --tts-engine auto

# Medição real escolhendo Edge-TTS e exportando JSON para comparação histórica
python scripts/benchmark_latency.py --runs 10 --tts-engine edge_tts --json-out data/bench_ttft_ttfa.json

# Medição apenas de TTFT (sem TTS)
python scripts/benchmark_latency.py --runs 10 --tts-engine none

# Validação 100% offline simulada (não lê .env nem acessa a rede)
python scripts/benchmark_latency.py --dry-run --runs 5
```

---

## 5. Stack Opcional via Docker Compose (`docker-compose.yml`)

```powershell
# LLM local (Ollama)
docker compose --profile local-llm up -d
docker exec -it jarvis-ollama ollama pull llama3.2:3b

# Gateway WhatsApp (Evolution API)
docker compose --profile whatsapp up -d
```

---

## 6. Testes Seguros e CI

O repositório mantém dois conjuntos de testes documentados em [docs/DIAGNOSTICO.md](DIAGNOSTICO.md):
- **Suíte segura (`scripts/run_safe_tests.py`):** roda localmente e no GitHub Actions (`windows-latest`) sem segredos, sem rede externa e sem efeitos colaterais no PC.
- **Testes legados com risco (27 métodos):** excluídos automaticamente do CI por acessarem rede externa, subprocessos reais, hardware de áudio ou caminhos fora de `TemporaryDirectory`.

```powershell
uv lock --check
ruff check .
python scripts/run_safe_tests.py -v
```
