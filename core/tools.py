"""Ferramentas (Function Calling / Tool Use) expostas ao cérebro LLM do JARVIS.

Permite que o LLM consulte dados em tempo real (clima, mercado, internet, notícias,
Olho de Deus, saúde do PC, Segundo Cérebro) e controle a interface HUD ou mídia
diretamente em linguagem natural — sem nunca mandar o usuário abrir um site.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from typing import Any, Callable

from core.llm import LLMMessage, ToolCall
from core.models import ActionResult, PendingConfirmation
from core.security import detect_prompt_injection, redact_pii_and_secrets, wrap_untrusted_content

_LOCAL_TOOL_CHANNELS: frozenset[str] = frozenset({"terminal", "hud", "voice"})
_REMOTE_RESTRICTED_TOOLS: frozenset[str] = frozenset(
    {
        "open_app_or_list_folder",
        "open_url",
        "control_pc_system",
        "control_windows_gui",
        "run_polyglot_module",
        "analyze_screen",
        "control_spotify",
        "get_pc_health",
        "dispatch_agent",
    }
)

_UNTRUSTED_OUTPUT_TOOLS = {"search_web", "get_news", "run_triage", "get_gods_eye_radar"}
_TRUSTED_KB_SOURCES = {"usuario", "jarvis_llm", "jarvis_mentor_biblico", "obsidian", "local", "jarvis_growth"}
_HIGH_RISK_PC_ACTIONS = {
    "run_powershell",
    "delete_path",
    "move_path",
    "restart_pc",
    "shutdown_pc",
    "empty_recycle_bin",
}
_HIGH_RISK_EXTERNAL_TOOLS = {
    "run_polyglot_module",
    "dispatch_agent",
    "open_url",
    "open_app_or_list_folder",
    "save_second_brain_note",
    "manage_memory",
}

_TOOL_HINT_RE = re.compile(
    r"\b("
    r"clima|tempo|chuva|temperatura|previsao|previsão|sol|vento|"
    r"dolar|dólar|euro|bitcoin|btc|bolsa|ibovespa|acao|ação|acoes|ações|cotacao|cotação|mercado|ticker|petr|vale|aapl|nvda|"
    r"pesquis|busc|procur|noticia|notícia|manchete|hoje|agora|atual|recente|2025|2026|ultimo|último|"
    r"olho\s+de\s+deus|radar|iss|estacao\s+espacial|terremoto|nasa|clima\s+espacial|"
    r"hud|aba|tela|widget|nucleo|núcleo|painel|enxerg|olhar\s+minha\s+tela|janela|janelas|focar|minimizar|maximizar|"
    r"pc|computador|maquina|máquina|cpu|ram|disco|bateria|saude|saúde|processo|temporario|temporário|"
    r"lixeira|esvaziar|reiniciar|desligar|bloquear|suspender|dormir|volume|som|mudo|silenciar|"
    r"abrir|abre|executar|rodar|fechar|matar|encerrar|apagar|excluir|deletar|mover|organizar|criar\s+pasta|"
    r"desktop|area\s+de\s+trabalho|área\s+de\s+trabalho|downloads|documentos|pasta|arquivo|powershell|comando|script|admin|privilegio|privilégio|"
    r"site|url|link|youtube|google|chrome|edge|navegador|github|whatsapp|email|e-mail|agenda|triagem|drive|"
    r"spotify|musica|música|tocar|pausar|proxima|próxima|anterior|"
    r"nota|anotar|salvar|lembrar|esquecer|remover|segundo\s+cerebro|segundo\s+cérebro|obsidian|hd|base|"
    r"biblia|bíblia|versiculo|versículo|salmo|salmos|proverbio|provérbio|evangelho|devocional|escritura|oracao|oração|deus|jesus|"
    r"agente|maestri|modulo|módulo|poliglota|doctor|diagnostico|diagnóstico|seguranca|segurança|auditoria"
    r")\b",
    re.IGNORECASE,
)


def should_attach_tools(user_text: str) -> bool:
    """Decide se vale enviar os schemas de ferramentas ao LLM (poupa ~2k tokens em conversa pura)."""
    text = (user_text or "").strip()
    if not text:
        return False
    if "http://" in text.lower() or "https://" in text.lower() or "www." in text.lower() or "\\" in text:
        return True
    return bool(_TOOL_HINT_RE.search(text))

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": (
                "Obtém o clima em tempo real (temperatura, sensação, chuva, vento, nuvens, mínima e máxima) "
                "para qualquer cidade. Use sempre que o usuário perguntar sobre clima, tempo, chuva ou temperatura."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {
                        "type": "string",
                        "description": "Nome da cidade (deixe vazio para usar a localização padrão configurada do usuário).",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_market_data",
            "description": (
                "Consulta cotações em tempo real de moedas (USD-BRL, EUR-BRL, BTC-BRL), bolsas "
                "(Ibovespa, S&P 500, Nasdaq) ou um ativo/ticker específico (ex.: PETR4.SA, VALE3.SA, AAPL, NVDA)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {
                        "type": "string",
                        "description": "Opcional: ticker ou par específico (ex.: USD-BRL, PETR4.SA, ^BVSP, AAPL). Vazio retorna resumo completo.",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": (
                "Pesquisa em tempo real na internet (Wikipedia, DuckDuckGo Web e Google News) sobre qualquer "
                "assunto atual ou conhecimento geral. Use sempre que precisar de fatos atualizados."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Termo ou pergunta a pesquisar na web."},
                    "save_to_kb": {
                        "type": "boolean",
                        "description": "Se true, salva automaticamente o resumo no Segundo Cérebro / HD externo.",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_news",
            "description": "Coleta as principais manchetes recentes em português (geral ou sobre um tema específico).",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Tema opcional (ex.: tecnologia, economia, Bahia, esportes)."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_gods_eye_radar",
            "description": (
                "Executa varredura situacional do módulo Olho de Deus (clima regional, terremotos USGS, "
                "queimadas/tempestades NASA EONET, bolsas/câmbio, notícias, ISS ao vivo e clima espacial NOAA) "
                "e pode abrir automaticamente a aba Olho de Deus no HUD."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "layers": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Camadas desejadas: weather_events, market, news_intel, space_infra.",
                    },
                    "city": {"type": "string", "description": "Cidade opcional para foco do radar."},
                    "open_panel": {
                        "type": "boolean",
                        "description": "Se true, alterna automaticamente o HUD para a aba Olho de Deus.",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "switch_hud_view",
            "description": (
                "Alterna a tela/modo do Neural HUD automaticamente sem precisar clicar: "
                "'gods-eye' (Olho de Deus), 'core' (Núcleo Neural), 'agents' (Agentes & Maestri), "
                "'polyglot' (Motor Poliglota & Doctor), 'widget' (Widget Compacto) ou 'full' (HUD Completo)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "view": {
                        "type": "string",
                        "enum": ["gods-eye", "core", "agents", "polyglot", "widget", "full"],
                        "description": "Destino visual no HUD.",
                    }
                },
                "required": ["view"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_pc_health",
            "description": "Verifica saúde atual do PC (CPU, RAM, disco, uptime, top processos e temporários).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_second_brain",
            "description": "Consulta notas e estudos salvos no Segundo Cérebro (HD externo / Obsidian Vault) e aprendizados.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Palavra-chave ou tema a buscar na base pessoal."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_second_brain_note",
            "description": "Grava uma nota estruturada em Markdown/SQLite no Segundo Cérebro (HD externo / fallback).",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Tópico/categoria da nota."},
                    "title": {"type": "string", "description": "Título claro da nota."},
                    "content": {"type": "string", "description": "Conteúdo completo da nota."},
                },
                "required": ["topic", "title", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "control_spotify",
            "description": "Controla reprodução de música/Spotify (play_pause, next, previous, open, search).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["play_pause", "next", "previous", "open", "search"],
                    },
                    "query": {"type": "string", "description": "Música, artista ou playlist (quando action='search')."},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_app_or_list_folder",
            "description": "Abre um aplicativo do PC ou lista arquivos de uma pasta (ex.: desktop, documentos, downloads, C:\\...).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["open_app", "list_folder"]},
                    "target": {"type": "string", "description": "Nome do aplicativo ou caminho/apelido da pasta."},
                },
                "required": ["action", "target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_url",
            "description": "Abre um site ou URL (ex.: YouTube, Google, GitHub, qualquer link http/https) no navegador padrão.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL completa ou domínio (ex.: https://youtube.com)."},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "control_pc_system",
            "description": (
                "Executa controle nativo real no Windows: esvaziar ou consultar lixeira, reiniciar/desligar/bloquear/suspender PC, "
                "cancelar desligamento, organizar desktop/pastas, apagar/mover arquivos ou pastas, criar pasta, ajustar volume, "
                "checar privilégios/UAC ou rodar comando PowerShell."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "empty_recycle_bin",
                            "recycle_bin_status",
                            "lock_pc",
                            "restart_pc",
                            "shutdown_pc",
                            "abort_power",
                            "sleep_pc",
                            "organize_folder",
                            "delete_path",
                            "move_path",
                            "create_folder",
                            "volume_up",
                            "volume_down",
                            "volume_mute",
                            "privilege_status",
                            "run_powershell",
                        ],
                    },
                    "target": {"type": "string", "description": "Caminho/pasta/arquivo ou comando PowerShell (quando aplicável)."},
                    "destination": {"type": "string", "description": "Caminho de destino (para move_path)."},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "dispatch_agent",
            "description": (
                "Despacha uma tarefa para um sub-agente especializado do JARVIS "
                "(pesquisador, engenheiro, organizador, triagem, sentinela ou agente customizado)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_name": {"type": "string", "description": "Nome do agente (ex.: pesquisador, engenheiro, organizador)."},
                    "goal": {"type": "string", "description": "Descrição clara da tarefa a executar."},
                    "background": {"type": "boolean", "description": "Se true, executa em segundo plano sem travar a conversa."},
                },
                "required": ["agent_name", "goal"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_polyglot_module",
            "description": "Executa um módulo poliglota (Node.js/TypeScript/Python/PowerShell/Bash/Go) em modules/polyglot/.",
            "parameters": {
                "type": "object",
                "properties": {
                    "module_name": {"type": "string", "description": "Nome do módulo (ex.: fast_sys_probe)."},
                },
                "required": ["module_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_triage",
            "description": "Executa triagem executiva de agenda, e-mails não lidos e observações (respeitando privacidade).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_doctor",
            "description": "Executa o diagnóstico completo do ambiente JARVIS Doctor (pacotes, áudio, palmas, Docker, WSL, Maestri, HD, boot e segurança).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_bible_passage",
            "description": (
                "Consulta qualquer passagem da Bíblia Sagrada (66 livros, tradução Almeida em português) por referência "
                "(ex.: 'Salmos 23', 'João 3:16', 'Filipenses 4:6-7') ou orientação bíblica por tema (ex.: 'ansiedade', 'sabedoria', 'trabalho', 'família')."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "reference": {"type": "string", "description": "Referência bíblica opcional (ex.: Salmos 23, Provérbios 3:5-6)."},
                    "topic": {"type": "string", "description": "Tema opcional para sabedoria bíblica (ex.: ansiedade, foco, perdão, finanças)."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_daily_devotional",
            "description": "Retorna o devocional do dia ou o Provérbio do dia (segundo o dia do mês) para mentoria espiritual e prática.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["devotional", "proverb"], "description": "Tipo: devotional ou proverb."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "analyze_screen",
            "description": "Captura a tela atual do computador em memória e analisa visualmente (erros, janelas, código, texto) via visão multimodal.",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "O que o usuário quer entender ou verificar na tela."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "control_windows_gui",
            "description": "Lista, foca, minimiza, maximiza ou fecha graciosamente janelas gráficas abertas no Windows.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "focus", "minimize", "maximize", "close"]},
                    "window_query": {"type": "string", "description": "Parte do título da janela (obrigatório exceto para list)."},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_memory",
            "description": "Gerencia a memória persistente do usuário: busca histórico, remove preferência, esquece aprendizado ou desativa item de rotina.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["search_history", "delete_preference", "delete_learning", "remove_routine"],
                    },
                    "target": {"type": "string", "description": "Termo de busca, chave de preferência, ID/texto do aprendizado ou título da rotina."},
                },
                "required": ["action", "target"],
            },
        },
    },
]


class JarvisToolExecutor:
    """Executa chamadas de ferramentas do LLM com firewall contra Prompt-Injection indireto e redação de segredos."""

    def __init__(
        self,
        context: Any,
        user_id: str = "local_user",
        channel: str = "terminal",
        allow_agent_dispatch: bool = True,
        initial_untrusted: bool = False,
    ) -> None:
        self._ctx = context
        self._user_id = user_id
        self._channel = channel
        self._allow_agent_dispatch = allow_agent_dispatch
        self._logger = logging.getLogger("jarvis.core.tools")
        self.pending_ui_action: dict[str, Any] | None = None
        self.pending_confirmation: Any = None
        self.tools_used: list[str] = []
        self.untrusted_data_seen: bool = bool(initial_untrusted)
        self.injection_detected: bool = False

    def _is_high_risk_call(self, call: ToolCall) -> bool:
        if call.name in _HIGH_RISK_EXTERNAL_TOOLS:
            return True
        if call.name == "control_pc_system":
            act = str((call.arguments or {}).get("action") or "").strip().lower()
            return act in _HIGH_RISK_PC_ACTIONS
        return False

    def _guard_against_prompt_injection(self, call: ToolCall) -> dict[str, Any] | None:
        """Se dados externos não confiáveis já entraram no contexto, força confirmação explícita em ações críticas."""
        if not self.untrusted_data_seen or not self._is_high_risk_call(call):
            return None

        args_snapshot = dict(call.arguments or {})
        action_desc = f"{call.name}({args_snapshot.get('action') or args_snapshot.get('module_name') or ''})"
        target_desc = str(args_snapshot.get("target") or args_snapshot.get("module_name") or action_desc)[:160]

        audit = getattr(self._ctx, "audit_logger", None)
        if audit is not None:
            try:
                audit.record(
                    action="security_alert",
                    target=action_desc,
                    status="blocked_needs_confirmation",
                    details=(
                        f"Firewall Prompt-Injection bloqueou execução automática após leitura de fonte externa "
                        f"(injection_signal={self.injection_detected}, target={target_desc})."
                    ),
                    user_id=self._user_id,
                    channel=self._channel,
                )
            except Exception:  # noqa: BLE001
                pass

        def _confirmed_exec() -> ActionResult:
            handler = getattr(self, f"_tool_{call.name}", None)
            if handler is None:
                return ActionResult(success=False, message=f"Ferramenta '{call.name}' indisponível.")
            out = handler(args_snapshot)
            msg = str(out.get("message") or out.get("stdout") or out.get("error") or "Ação executada.")
            return ActionResult(success=bool(out.get("ok")), message=msg, data=out, audit_logged=True)

        self.pending_confirmation = PendingConfirmation(
            action_id=str(uuid.uuid4())[:8],
            action_type=f"security_confirm_{call.name}",
            target=target_desc,
            summary=f"Executar {action_desc} em '{target_desc}' (proteção anti-prompt-injection)",
            execute_callback=_confirmed_exec,
        )
        return {
            "ok": False,
            "requires_confirmation": True,
            "security_blocked": True,
            "message": (
                f"Proteção anti-prompt-injection: como consultei conteúdo externo nesta conversa, "
                f"exijo sua confirmação explícita antes de executar {action_desc} ('{target_desc}'). "
                "Responda 'sim' para autorizar ou 'não' para cancelar."
            ),
        }

    def execute_call(self, call: ToolCall) -> str:
        self.tools_used.append(call.name)
        args = call.arguments or {}
        try:
            # Segurança Fase 3: canais remotos (ex.: Telegram) não podem acionar ferramentas de PC/arquivos/tela/Pilot
            if (self._channel or "").strip().lower() not in _LOCAL_TOOL_CHANNELS and call.name in _REMOTE_RESTRICTED_TOOLS:
                audit = getattr(self._ctx, "audit_logger", None)
                if audit is not None:
                    try:
                        audit.record(
                            action="remote_tool_denied",
                            target=call.name,
                            status="denied",
                            details=f"Ferramenta local '{call.name}' negada por padrão no canal remoto '{self._channel}'.",
                            user_id=self._user_id,
                            channel=self._channel,
                        )
                    except Exception:  # noqa: BLE001
                        pass
                return json.dumps(
                    {
                        "ok": False,
                        "error": (
                            f"Acesso negado: ferramenta '{call.name}' (PC/arquivos/tela/Pilot) é bloqueada por padrão "
                            f"em canais remotos ({self._channel}) sem confirmação local."
                        ),
                    },
                    ensure_ascii=False,
                )

            if call.name == "dispatch_agent" and not self._allow_agent_dispatch:
                return json.dumps(
                    {"ok": False, "error": "Sub-agentes não podem despachar outros sub-agentes recursivamente."},
                    ensure_ascii=False,
                )

            guarded = self._guard_against_prompt_injection(call)
            if guarded is not None:
                return json.dumps(guarded, ensure_ascii=False)

            handler = getattr(self, f"_tool_{call.name}", None)
            if handler is None:
                return json.dumps({"ok": False, "error": f"Ferramenta '{call.name}' desconhecida."}, ensure_ascii=False)
            result = handler(args)
            serialized = redact_pii_and_secrets(json.dumps(result, ensure_ascii=False, default=str))
            if len(serialized) > 3200:
                serialized = serialized[:3180] + '..."}'

            if call.name in _UNTRUSTED_OUTPUT_TOOLS or (
                call.name == "search_second_brain" and isinstance(result, dict) and result.get("has_external_sources")
            ):
                self.untrusted_data_seen = True
                hits = detect_prompt_injection(serialized)
                if hits:
                    self.injection_detected = True
                    self._logger.warning("Possível prompt-injection detectado no retorno de '%s': %s", call.name, hits)
                    audit = getattr(self._ctx, "audit_logger", None)
                    if audit is not None:
                        try:
                            audit.record(
                                action="security_alert",
                                target=call.name,
                                status="prompt_injection_flagged",
                                details=f"Padrões suspeitos neutralizados: {', '.join(hits[:4])}",
                                user_id=self._user_id,
                                channel=self._channel,
                            )
                        except Exception:  # noqa: BLE001
                            pass
                serialized = wrap_untrusted_content(source=call.name, content=serialized)
            return serialized
        except Exception as exc:  # noqa: BLE001
            self._logger.warning("Erro ao executar tool '%s': %s", call.name, exc)
            return json.dumps({"ok": False, "error": redact_pii_and_secrets(str(exc))}, ensure_ascii=False)

    def _tool_get_weather(self, args: dict[str, Any]) -> dict[str, Any]:
        raw_city = str(args.get("city") or "").strip()
        if raw_city.lower() in {"", "aqui", "local", "minha cidade", "atual", "hoje"}:
            ge_cfg = self._ctx.config.gods_eye
            rep, err = self._ctx.sensors["weather"].get_weather_by_coords(
                lat=ge_cfg.focus_lat,
                lon=ge_cfg.focus_lon,
                city=ge_cfg.focus_city,
                region=ge_cfg.focus_region,
                country=ge_cfg.focus_country,
            )
        else:
            rep, err = self._ctx.sensors["weather"].get_weather(city=raw_city)
        if err or rep is None:
            return {"ok": False, "error": err or "Clima indisponível no momento."}
        return {"ok": True, "weather": rep.__dict__}

    def _tool_get_market_data(self, args: dict[str, Any]) -> dict[str, Any]:
        symbol = str(args.get("symbol") or "").strip()
        fin = self._ctx.sensors["finance"]
        if symbol:
            if "-" in symbol or symbol.upper() in {"USD", "EUR", "BTC", "DOLAR", "EURO", "BITCOIN"}:
                pair_map = {"DOLAR": "USD-BRL", "USD": "USD-BRL", "EURO": "EUR-BRL", "EUR": "EUR-BRL", "BITCOIN": "BTC-BRL", "BTC": "BTC-BRL"}
                pair = pair_map.get(symbol.upper(), symbol.upper())
                q, err = fin.get_quote(pair)
                if err or q is None:
                    return {"ok": False, "error": err}
                return {"ok": True, "quote": q.__dict__}
            asset = fin.get_market_asset(symbol)
            return {"ok": asset.available, "asset": asset.__dict__}

        ge = self._ctx.sensors.get("gods_eye")
        if ge is not None:
            return {"ok": True, "market": ge.collect_market(force_refresh=False)}
        q, err = fin.get_quote("USD-BRL")
        return {"ok": q is not None, "quote": q.__dict__ if q else None, "error": err}

    def _tool_search_web(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or "").strip()
        if not query:
            return {"ok": False, "error": "Consulta vazia."}
        web = self._ctx.sensors["web_research"]
        res = web.research_topic(query)
        snippets = web.search_live_snippets(query, limit=4) if not res.success else []
        saved_path = ""
        if args.get("save_to_kb") and res.success:
            entry, _st = self._ctx.knowledge_base.save_entry(
                topic="estudos_web",
                title=res.title,
                summary=res.summary,
                content=res.details,
                source=res.source,
                source_url=res.source_url,
                tags=("pesquisa", "web"),
            )
            saved_path = entry.markdown_path
        return {
            "ok": res.success or bool(snippets),
            "title": res.title,
            "summary": res.summary,
            "details": res.details[:1800],
            "source": res.source,
            "source_url": res.source_url,
            "fetched_at": res.fetched_at,
            "extra_snippets": snippets,
            "saved_to_kb": saved_path,
        }

    def _tool_get_news(self, args: dict[str, Any]) -> dict[str, Any]:
        topic = str(args.get("topic") or "").strip() or None
        items, err = self._ctx.sensors["web_research"].fetch_headlines(topic=topic, limit=6)
        if err:
            return {"ok": False, "error": err}
        return {
            "ok": True,
            "headlines": [
                {"title": i.title, "source": i.source, "published_at": i.published_at, "link": i.link}
                for i in items
            ],
        }

    def _tool_get_gods_eye_radar(self, args: dict[str, Any]) -> dict[str, Any]:
        ge = self._ctx.sensors.get("gods_eye")
        if ge is None:
            return {"ok": False, "error": "Olho de Deus não inicializado."}
        layers = args.get("layers")
        city = str(args.get("city") or "").strip() or None
        snap = ge.collect_snapshot(
            layers=layers if isinstance(layers, list) and layers else None,
            force_refresh=False,
            city_override=city,
        )
        if args.get("open_panel", True):
            self.pending_ui_action = {"action": "switch_view", "view": "gods-eye", "city": city or ""}
        return {"ok": True, "briefing": ge.format_briefing_text(snap), "focus": snap.get("focus")}

    def _tool_switch_hud_view(self, args: dict[str, Any]) -> dict[str, Any]:
        view = str(args.get("view") or "core").strip().lower()
        if view in {"widget", "full"}:
            self.pending_ui_action = {"action": "set_mode", "mode": view}
        elif view in {"gods-eye", "agents", "polyglot", "core"}:
            self.pending_ui_action = {"action": "switch_view", "view": view}
        else:
            self.pending_ui_action = {"action": "switch_view", "view": "core"}
        return {"ok": True, "ui_action": self.pending_ui_action}

    def _tool_get_pc_health(self, _args: dict[str, Any]) -> dict[str, Any]:
        res = self._ctx.pc_controller.diagnose_pc_health(
            system_sensor=self._ctx.sensors["system"],
            knowledge_base=self._ctx.knowledge_base,
            user_id=self._user_id,
            channel=self._channel,
        )
        return {"ok": res.success, "report": res.message, "data": res.data}

    def _tool_search_second_brain(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query") or "").strip()
        kb_hits = self._ctx.knowledge_base.search(query, limit=5) if query else self._ctx.knowledge_base.list_recent(limit=5)
        learnings = self._ctx.memory.search_learnings(query, limit=5) if query else self._ctx.memory.list_learnings(limit=5)
        has_external = any((e.source or "").strip().lower() not in _TRUSTED_KB_SOURCES for e in kb_hits)
        return {
            "ok": True,
            "has_external_sources": has_external,
            "notes": [
                {"id": e.id, "topic": e.topic, "title": e.title, "summary": e.summary[:240], "source": e.source, "created_at": e.created_at}
                for e in kb_hits
            ],
            "learnings": [
                {"category": item.category, "content": item.content, "created_at": item.created_at}
                for item in learnings
            ],
        }

    def _tool_save_second_brain_note(self, args: dict[str, Any]) -> dict[str, Any]:
        topic = str(args.get("topic") or "geral").strip()
        title = str(args.get("title") or "Nota JARVIS").strip()
        content = str(args.get("content") or "").strip()
        if not content:
            return {"ok": False, "error": "Conteúdo vazio."}
        entry, st = self._ctx.knowledge_base.save_entry(
            topic=topic,
            title=title,
            summary=content[:260],
            content=content,
            source="jarvis_llm",
            tags=("nota",),
        )
        return {
            "ok": True,
            "entry_id": entry.id,
            "path": entry.markdown_path,
            "using_external_drive": st.using_external_drive,
        }

    def _tool_control_spotify(self, args: dict[str, Any]) -> dict[str, Any]:
        sp = self._ctx.spotify
        if sp is None:
            return {"ok": False, "error": "Spotify não inicializado."}
        action = str(args.get("action") or "play_pause").strip().lower()
        if action == "next":
            res = sp.next_track()
        elif action == "previous":
            res = sp.previous_track()
        elif action == "open":
            res = sp.open_spotify()
        elif action == "search":
            res = sp.search_and_open(str(args.get("query") or ""))
        else:
            res = sp.play_pause()
        return {"ok": res.success, "message": res.message}

    def _tool_dispatch_agent(self, args: dict[str, Any]) -> dict[str, Any]:
        factory = getattr(self._ctx, "sub_agents", None)
        if factory is None or not hasattr(factory, "dispatch"):
            return {"ok": False, "error": "Fábrica de agentes indisponível."}
        out = factory.dispatch(
            agent_name=str(args.get("agent_name") or ""),
            goal=str(args.get("goal") or ""),
            context=self._ctx,
            background=bool(args.get("background", False)),
            untrusted_context=self.untrusted_data_seen,
        )
        if isinstance(out, dict):
            return {"ok": True, **out}
        if getattr(out, "pending_confirmation", None) is not None:
            self.pending_confirmation = out.pending_confirmation
        return {"ok": out.success, "agent": out.agent_name, "summary": out.summary, "artifacts": list(out.artifacts)}

    def _tool_run_polyglot_module(self, args: dict[str, Any]) -> dict[str, Any]:
        poly = getattr(self._ctx, "polyglot", None)
        if poly is None:
            return {"ok": False, "error": "Motor poliglota indisponível."}
        res = poly.run_module(str(args.get("module_name") or ""), user_id=self._user_id, channel=self._channel)
        return {"ok": res.success, "language": res.language, "runtime": res.runtime_used, "stdout": res.stdout, "stderr": res.stderr}

    def _tool_run_triage(self, _args: dict[str, Any]) -> dict[str, Any]:
        triage = getattr(self._ctx, "triage", None)
        if triage is None:
            return {"ok": False, "error": "Triagem indisponível."}
        rep = triage.run_triage(include_private_details=False)
        return {"ok": True, "triage": rep, "summary": triage.format_summary(rep)}

    def _tool_run_doctor(self, _args: dict[str, Any]) -> dict[str, Any]:
        doctor = getattr(self._ctx, "doctor", None)
        if doctor is None:
            return {"ok": False, "error": "Doctor indisponível."}
        rep = doctor.run_all()
        return {"ok": True, "doctor": rep, "report": doctor.format_report(rep)}

    def _tool_open_app_or_list_folder(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "").strip().lower()
        target = str(args.get("target") or "").strip()
        if not target:
            return {"ok": False, "error": "Alvo não informado."}
        if action == "list_folder":
            res = self._ctx.pc_controller.list_directory(target, user_id=self._user_id, channel=self._channel)
        elif target.lower().startswith(("http://", "https://", "www.")):
            res = self._ctx.pc_controller.open_url(target, user_id=self._user_id, channel=self._channel)
        else:
            res = self._ctx.pc_controller.open_application(target, user_id=self._user_id, channel=self._channel)
        return {"ok": res.success, "message": res.message}

    def _tool_open_url(self, args: dict[str, Any]) -> dict[str, Any]:
        url = str(args.get("url") or "").strip()
        if not url:
            return {"ok": False, "error": "URL não informada."}
        res = self._ctx.pc_controller.open_url(url, user_id=self._user_id, channel=self._channel)
        return {"ok": res.success, "message": res.message}

    def _tool_control_pc_system(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "").strip().lower()
        target = str(args.get("target") or "").strip()
        destination = str(args.get("destination") or "").strip()
        pc = self._ctx.pc_controller
        uid, ch = self._user_id, self._channel

        if action == "empty_recycle_bin":
            res = pc.empty_recycle_bin(user_id=uid, channel=ch)
        elif action == "recycle_bin_status":
            res = pc.get_recycle_bin_status(user_id=uid, channel=ch)
        elif action == "lock_pc":
            res = pc.lock_computer(user_id=uid, channel=ch)
        elif action == "restart_pc":
            res = pc.restart_computer(user_id=uid, channel=ch)
        elif action == "shutdown_pc":
            res = pc.shutdown_computer(user_id=uid, channel=ch)
        elif action == "abort_power":
            res = pc.abort_power_action(user_id=uid, channel=ch)
        elif action == "sleep_pc":
            res = pc.sleep_computer(user_id=uid, channel=ch)
        elif action == "organize_folder":
            res = pc.organize_directory(target or "desktop", user_id=uid, channel=ch)
        elif action == "delete_path":
            res = pc.request_delete_file(target, user_id=uid, channel=ch)
        elif action == "move_path":
            res = pc.request_move_file(target, destination, user_id=uid, channel=ch)
        elif action == "create_folder":
            res = pc.create_directory(target, user_id=uid, channel=ch)
        elif action == "volume_up":
            res = pc.adjust_system_volume("up", user_id=uid, channel=ch)
        elif action == "volume_down":
            res = pc.adjust_system_volume("down", user_id=uid, channel=ch)
        elif action == "volume_mute":
            res = pc.adjust_system_volume("mute", user_id=uid, channel=ch)
        elif action == "privilege_status":
            res = pc.get_privilege_status(user_id=uid, channel=ch)
        elif action == "run_powershell":
            res = pc.run_system_command(target, user_id=uid, channel=ch)
        else:
            return {"ok": False, "error": f"Ação de sistema desconhecida: '{action}'."}

        if res.requires_confirmation and res.pending_confirmation is not None:
            self.pending_confirmation = res.pending_confirmation
        return {
            "ok": res.success,
            "message": res.message,
            "requires_confirmation": res.requires_confirmation,
            "data": res.data,
        }

    def _tool_lookup_bible_passage(self, args: dict[str, Any]) -> dict[str, Any]:
        bible = self._ctx.sensors.get("bible")
        if bible is None:
            return {"ok": False, "error": "Serviço Bíblico não inicializado."}
        reference = str(args.get("reference") or "").strip()
        topic = str(args.get("topic") or "").strip()
        if reference:
            passage = bible.lookup_passage(reference)
            if passage.available:
                return {
                    "ok": True,
                    "reference": passage.reference,
                    "book_info": passage.book_info,
                    "translation": passage.translation,
                    "text": passage.text[:1600],
                    "source": passage.source,
                }
            return {"ok": False, "error": passage.error or f"Não encontrei '{reference}'."}
        if topic:
            guide = bible.search_by_theme(topic)
            if guide is not None:
                return {"ok": True, **guide}
            return {"ok": False, "error": f"Tema '{topic}' sem guia pré-indexado; responda com base nas Escrituras."}
        dev = bible.get_daily_devotional()
        return {"ok": True, "devotional": dev.__dict__}

    def _tool_get_daily_devotional(self, args: dict[str, Any]) -> dict[str, Any]:
        bible = self._ctx.sensors.get("bible")
        if bible is None:
            return {"ok": False, "error": "Serviço Bíblico não inicializado."}
        kind = str(args.get("kind") or "devotional").strip().lower()
        if kind == "proverb":
            chapter, passage = bible.get_proverb_of_the_day()
            return {"ok": True, "chapter": chapter, "passage": passage.__dict__}
        return {"ok": True, "devotional": bible.get_daily_devotional().__dict__}

    def _tool_analyze_screen(self, args: dict[str, Any]) -> dict[str, Any]:
        question = str(args.get("question") or "").strip()
        res = self._ctx.pc_controller.analyze_screen(
            question=question,
            llm=self._ctx.llm,
            user_id=self._user_id,
            channel=self._channel,
        )
        return {"ok": res.success, "analysis": res.message, "data": res.data}

    def _tool_control_windows_gui(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "list").strip().lower()
        query = str(args.get("window_query") or "").strip()
        pc = self._ctx.pc_controller
        if action == "list":
            res = pc.list_windows(user_id=self._user_id, channel=self._channel)
            return {"ok": res.success, "message": res.message, "windows": res.data.get("windows", [])[:15]}
        res = pc.control_window(query=query, action=action, user_id=self._user_id, channel=self._channel)
        return {"ok": res.success, "message": res.message}

    def _tool_manage_memory(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "").strip().lower()
        target = str(args.get("target") or "").strip()
        mem = self._ctx.memory
        if not target:
            return {"ok": False, "error": "Alvo não informado."}
        if action == "search_history":
            hits = mem.search_history(target, limit=6)
            return {
                "ok": True,
                "results": [
                    {"time": h.timestamp, "user": h.user_text[:180], "assistant": h.assistant_text[:180]}
                    for h in hits
                ],
            }
        if action == "delete_preference":
            ok = mem.delete_preference(target)
            return {"ok": ok, "message": f"Preferência '{target}' removida." if ok else f"Preferência '{target}' não encontrada."}
        if action == "delete_learning":
            count = mem.delete_learning(target)
            return {"ok": count > 0, "removed": count, "message": f"{count} aprendizado(s) removido(s)." if count else "Nenhum aprendizado correspondente encontrado."}
        if action == "remove_routine":
            count = mem.deactivate_routine_item(target)
            return {"ok": count > 0, "removed": count, "message": f"{count} item(ns) de rotina removido(s)." if count else "Nenhum item de rotina correspondente encontrado."}
        return {"ok": False, "error": f"Ação de memória desconhecida: '{action}'."}


def run_llm_with_tools(
    llm: Any,
    messages: list[LLMMessage],
    context: Any,
    user_id: str = "local_user",
    channel: str = "terminal",
    max_rounds: int = 3,
    max_tokens: int | None = None,
    enable_tools: bool = True,
    on_delta: Callable[[str], None] | None = None,
    allow_agent_dispatch: bool = True,
    initial_untrusted: bool = False,
    voice_mode: bool = False,
    enable_thinking: bool | None = None,
) -> tuple[Any, dict[str, Any] | None, list[str]]:
    """Executa conversa com o LLM suportando múltiplas rodadas de Function Calling + streaming final."""
    executor = JarvisToolExecutor(
        context=context,
        user_id=user_id,
        channel=channel,
        allow_agent_dispatch=allow_agent_dispatch,
        initial_untrusted=initial_untrusted,
    )
    active_schemas = (
        TOOL_SCHEMAS
        if allow_agent_dispatch
        else [t for t in TOOL_SCHEMAS if t.get("function", {}).get("name") != "dispatch_agent"]
    )
    conversation = list(messages)
    last_resp = None

    def _call_chat(msgs: list[LLMMessage], tools_arg: list[dict[str, Any]] | None, stream_cb: Callable[[str], None] | None) -> Any:
        kwargs: dict[str, Any] = {"tools": tools_arg}
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        extra_v10: dict[str, Any] = {"voice_mode": voice_mode}
        if enable_thinking is not None:
            extra_v10["enable_thinking"] = enable_thinking
        if stream_cb is not None and not tools_arg:
            try:
                return llm.chat(msgs, on_delta=stream_cb, **kwargs, **extra_v10)
            except TypeError:
                try:
                    return llm.chat(msgs, on_delta=stream_cb, **kwargs)
                except TypeError:
                    pass
        try:
            return llm.chat(msgs, **kwargs, **extra_v10)
        except TypeError:
            try:
                return llm.chat(msgs, **kwargs)
            except TypeError:
                return llm.chat(msgs, tools=tools_arg)

    if not enable_tools:
        resp = _call_chat(conversation, None, on_delta)
        return resp, executor.pending_ui_action, executor.tools_used

    confirm_text_override: str | None = None
    for _round in range(max(1, max_rounds)):
        resp = _call_chat(conversation, active_schemas, None)
        last_resp = resp
        if not resp.success:
            return resp, executor.pending_ui_action, executor.tools_used

        if not resp.tool_calls:
            if on_delta is not None and resp.content:
                on_delta(resp.content)
            return resp, executor.pending_ui_action, executor.tools_used

        conversation.append(
            LLMMessage(
                role="assistant",
                content=resp.content,
                tool_calls=resp.tool_calls,
            )
        )
        for call in resp.tool_calls:
            tool_output = executor.execute_call(call)
            conversation.append(
                LLMMessage(
                    role="tool",
                    content=tool_output,
                    tool_call_id=call.id,
                    name=call.name,
                )
            )
            # Para imediatamente na primeira confirmação pendente (evita sobrescrita e latência extra)
            if executor.pending_confirmation is not None:
                try:
                    parsed_tool = json.loads(tool_output)
                    if isinstance(parsed_tool, dict) and parsed_tool.get("message"):
                        confirm_text_override = str(parsed_tool["message"])
                except json.JSONDecodeError:
                    pass
                break
        if executor.pending_confirmation is not None:
            break

    # Se há confirmação pendente com mensagem pronta, devolve imediatamente sem desperdiçar 1 rodada extra de LLM
    if executor.pending_confirmation is not None and confirm_text_override and last_resp is not None:
        from core.llm import LLMResponse

        fast_confirm = LLMResponse(
            success=True,
            content=confirm_text_override,
            model=getattr(last_resp, "model", ""),
            provider=getattr(last_resp, "provider", ""),
            key_used=getattr(last_resp, "key_used", ""),
            rotations=getattr(last_resp, "rotations", 0),
            failovers=getattr(last_resp, "failovers", 0),
            warnings=tuple(getattr(last_resp, "warnings", ()) or ()),
        )
        if on_delta is not None:
            on_delta(confirm_text_override)
        try:
            object.__setattr__(fast_confirm, "_pending_confirmation", executor.pending_confirmation)
        except Exception:  # noqa: BLE001
            pass
        return fast_confirm, executor.pending_ui_action, executor.tools_used

    # Rodada final sem tools — usa streaming para latência percebida mínima
    final_resp = _call_chat(conversation, None, on_delta)
    resolved = final_resp if final_resp.success else last_resp
    if executor.pending_confirmation is not None and resolved is not None:
        # Anexa referência para BrainChatSkill propagar confirmação ao orquestrador
        try:
            object.__setattr__(resolved, "_pending_confirmation", executor.pending_confirmation)
        except Exception:  # noqa: BLE001
            pass
    return resolved, executor.pending_ui_action, executor.tools_used
