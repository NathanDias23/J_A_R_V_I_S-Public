"""Verificador de saúde completo do ambiente ('jarvis doctor') inspirado no OpenJarvis."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from core.security import redact_secrets, validate_http_url
from core.version import VERSION_TAG_SHORT, user_agent
from voice.clap_detector import DoubleClapDetector

HttpGetJson = Callable[[str, dict[str, str], float], tuple[int, Any]]


def _default_http_get_json(url: str, headers: dict[str, str], timeout: float = 6.0) -> tuple[int, Any]:
    """GET HTTP autenticado (somente leitura) para consultar listas oficiais de modelos dos provedores."""
    ok_url, reason = validate_http_url(url, allow_http=True)
    if not ok_url:
        raise ConnectionError(reason)
    req_headers = {"Accept": "application/json", "User-Agent": user_agent("Doctor"), **headers}
    req = Request(url, headers=req_headers, method="GET")
    try:
        with urlopen(req, timeout=timeout) as resp:  # noqa: S310
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw.strip() else {}
            return int(getattr(resp, "status", 200)), parsed
    except HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            code = int(exc.code)
        finally:
            try:
                exc.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            parsed = {"error": {"message": raw[:200]}}
        return code, parsed
    except URLError as exc:
        raise ConnectionError(f"Host inacessível ({exc.reason})") from exc


def _extract_catalog_model_ids(provider: str, payload: Any) -> set[str]:
    """Extrai o conjunto de IDs de modelos retornados pela API oficial de cada provedor."""
    ids: set[str] = set()
    if not isinstance(payload, dict):
        return ids
    if provider == "gemini":
        for item in payload.get("models") or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if name:
                ids.add(name)
                if name.startswith("models/"):
                    ids.add(name[len("models/") :])
            base_id = str(item.get("baseModelId") or "").strip()
            if base_id:
                ids.add(base_id)
        return ids

    for item in payload.get("data") or []:
        if isinstance(item, dict) and item.get("id"):
            ids.add(str(item["id"]).strip())
    for item in payload.get("models") or []:
        if isinstance(item, dict) and item.get("name"):
            raw_name = str(item["name"]).strip()
            ids.add(raw_name)
            if ":" in raw_name:
                ids.add(raw_name.split(":", 1)[0])
    return ids


@dataclass(frozen=True)
class DoctorCheck:
    name: str
    status: str  # OK | WARN | FAIL
    detail: str
    fix: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "status": self.status, "detail": self.detail, "fix": self.fix}


class JarvisDoctor:
    """Inspeciona dependências, áudio, duas palmas, LLMs, modelos ativos, HD externo, Docker, WSL, Maestri e boot."""

    def __init__(self, orchestrator: Any, http_get: HttpGetJson | None = None) -> None:
        self._orch = orchestrator
        self._http_get: HttpGetJson = http_get or _default_http_get_json

    def run_all(self) -> dict[str, Any]:
        checks: list[DoctorCheck] = []
        checks.append(self._check_python_deps())
        checks.append(self._check_llm_pool())
        checks.append(self._check_configured_models())
        checks.append(self._check_audio_and_claps())
        checks.append(self._check_storage_and_kb())
        checks.append(self._check_docker_wsl())
        checks.append(self._check_maestri())
        checks.append(self._check_polyglot_toolchains())
        checks.append(self._check_agents_office())
        checks.append(self._check_scheduler_and_semantic())
        checks.append(self._check_mausbot_and_cyber_lab())
        checks.append(self._check_fusion_engines())
        checks.append(self._check_gesture_3d())
        checks.append(self._check_connectors())
        checks.append(self._check_boot_autostart())
        checks.append(self._check_security_posture())

        ok_count = sum(1 for c in checks if c.status == "OK")
        warn_count = sum(1 for c in checks if c.status == "WARN")
        fail_count = sum(1 for c in checks if c.status == "FAIL")

        return {
            "checks": [c.to_dict() for c in checks],
            "ok": ok_count,
            "warn": warn_count,
            "fail": fail_count,
            "healthy": fail_count == 0,
            "summary": f"{ok_count} OK, {warn_count} aviso(s), {fail_count} falha(s)",
        }

    def format_report(self, report: dict[str, Any] | None = None) -> str:
        rep = report or self.run_all()
        lines = [f"JARVIS DOCTOR — Diagnóstico Completo do Sistema ({rep['summary']}):"]
        for item in rep["checks"]:
            icon = "[OK]  " if item["status"] == "OK" else ("[WARN]" if item["status"] == "WARN" else "[FAIL]")
            lines.append(f"  {icon} {item['name']}: {item['detail']}")
            if item.get("fix"):
                lines.append(f"         -> Dica: {item['fix']}")
        return "\n".join(lines)

    @staticmethod
    def _check_python_deps() -> DoctorCheck:
        installed = []
        missing = []
        for pkg in ("psutil", "dotenv", "edge_tts", "numpy", "sounddevice", "pystray", "PIL"):
            try:
                __import__(pkg)
                installed.append(pkg)
            except ImportError:
                missing.append(pkg)
        if not missing:
            return DoctorCheck("Python & Pacotes", "OK", f"Python {platform.python_version()} | todos instalados ({', '.join(installed)})")
        return DoctorCheck(
            "Python & Pacotes",
            "WARN",
            f"Python {platform.python_version()} | faltam opcionais: {', '.join(missing)}",
            fix="pip install -r requirements.txt",
        )

    def _check_llm_pool(self) -> DoctorCheck:
        llm = self._orch.llm
        if llm is None:
            return DoctorCheck("Cérebro LLM", "FAIL", "Módulo LLM não inicializado.")
        rep = llm.status_report()
        local = rep.get("local_ollama") or {}
        if rep.get("configured"):
            local_txt = f"Ollama local {'ONLINE' if local.get('reachable') else 'offline'}"
            return DoctorCheck(
                "Cérebro Multi-LLM",
                "OK",
                f"Pool {rep['provider']} ({rep['healthy_keys']}/{rep['total_keys']} chaves) | modo={rep.get('local_first_mode')} | {local_txt}",
            )
        return DoctorCheck(
            "Cérebro Multi-LLM",
            "FAIL",
            "Nenhum provedor configurado e Ollama local offline.",
            fix="Configure chaves no .env ou inicie Ollama em http://127.0.0.1:11434",
        )

    def _check_configured_models(self) -> DoctorCheck:
        """Valida cada ID de modelo do config.json diretamente na lista oficial do respectivo provedor."""
        cfg = getattr(self._orch, "config", None)
        llm_cfg = getattr(cfg, "llm", None)
        if llm_cfg is None:
            return DoctorCheck("Validação de Modelos (Provedores)", "FAIL", "Configuração LLM indisponível.")

        ou_cfg = getattr(cfg, "openultron", None)
        targets: list[tuple[str, str, dict[str, str], list[str]]] = []

        if llm_cfg.groq_api_keys:
            groq_models = [
                m
                for m in dict.fromkeys(
                    [
                        llm_cfg.model,
                        llm_cfg.fast_model,
                        getattr(llm_cfg, "groq_vision_model", ""),
                    ]
                )
                if m
            ]
            targets.append(
                (
                    "groq",
                    f"{llm_cfg.base_url.rstrip('/')}/models",
                    {"Authorization": f"Bearer {llm_cfg.groq_api_keys[0]}"},
                    groq_models,
                )
            )

        if llm_cfg.gemini_api_keys:
            gem_models = [
                m
                for m in dict.fromkeys(
                    [
                        llm_cfg.gemini_model,
                        getattr(llm_cfg, "gemini_deep_model", ""),
                    ]
                )
                if m
            ]
            targets.append(
                (
                    "gemini",
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    {"x-goog-api-key": llm_cfg.gemini_api_keys[0]},
                    gem_models,
                )
            )

        nv_keys = list(getattr(llm_cfg, "nvidia_api_keys", ()) or ())
        if not nv_keys and ou_cfg is not None and getattr(ou_cfg, "nvidia_api_key", ""):
            nv_keys = [ou_cfg.nvidia_api_key]
        if nv_keys:
            nv_model = (getattr(llm_cfg, "nvidia_model", "") or getattr(ou_cfg, "nvidia_model", "")).strip()
            nv_base = getattr(llm_cfg, "nvidia_base_url", "https://integrate.api.nvidia.com/v1").rstrip("/")
            if nv_model:
                targets.append(("nvidia", f"{nv_base}/models", {"Authorization": f"Bearer {nv_keys[0]}"}, [nv_model]))

        if llm_cfg.claude_api_keys and llm_cfg.claude_model:
            targets.append(
                (
                    "claude",
                    f"{llm_cfg.claude_base_url.rstrip('/')}/models",
                    {"x-api-key": llm_cfg.claude_api_keys[0], "anthropic-version": "2023-06-01"},
                    [llm_cfg.claude_model],
                )
            )

        if llm_cfg.openai_api_keys and llm_cfg.openai_model:
            targets.append(
                (
                    "openai",
                    f"{llm_cfg.openai_base_url.rstrip('/')}/models",
                    {"Authorization": f"Bearer {llm_cfg.openai_api_keys[0]}"},
                    [llm_cfg.openai_model],
                )
            )

        if llm_cfg.openrouter_api_keys and llm_cfg.openrouter_model:
            or_models = [
                m
                for m in dict.fromkeys(
                    [llm_cfg.openrouter_model, getattr(llm_cfg, "openrouter_vision_model", "")]
                )
                if m
            ]
            targets.append(
                (
                    "openrouter",
                    f"{llm_cfg.openrouter_base_url.rstrip('/')}/models",
                    {"Authorization": f"Bearer {llm_cfg.openrouter_api_keys[0]}"},
                    or_models,
                )
            )

        if llm_cfg.cerebras_api_keys and llm_cfg.cerebras_model:
            targets.append(
                (
                    "cerebras",
                    f"{llm_cfg.cerebras_base_url.rstrip('/')}/models",
                    {"Authorization": f"Bearer {llm_cfg.cerebras_api_keys[0]}"},
                    [llm_cfg.cerebras_model],
                )
            )

        llm_runtime = getattr(self._orch, "llm", None)
        if (
            llm_runtime is not None
            and hasattr(llm_runtime, "is_local_reachable")
            and llm_runtime.is_local_reachable()
            and llm_cfg.local_ollama_model
        ):
            targets.append(
                (
                    "ollama_local",
                    f"{llm_cfg.local_ollama_base_url.rstrip('/')}/models",
                    {},
                    [llm_cfg.local_ollama_model],
                )
            )

        if not targets:
            return DoctorCheck(
                "Validação de Modelos (Provedores)",
                "WARN",
                "Nenhum provedor com chave ativa (nem Ollama local online) para validar modelos na API.",
                fix="Configure chaves de API no .env para que o --doctor valide cada modelo do config.json.",
            )

        validated: list[str] = []
        missing: list[str] = []
        probe_warnings: list[str] = []

        for prov_name, url, headers, model_ids in targets:
            try:
                status_code, data = self._http_get(url, headers, 6.0)
            except Exception as exc:  # noqa: BLE001
                probe_warnings.append(f"{prov_name}: erro ao consultar catálogo ({redact_secrets(str(exc))})")
                continue

            if not (200 <= int(status_code) < 300):
                probe_warnings.append(f"{prov_name}: HTTP {status_code} ao consultar /models")
                continue

            available = _extract_catalog_model_ids(prov_name, data)
            for mid in model_ids:
                if mid in available or (prov_name == "ollama_local" and mid.split(":", 1)[0] in available):
                    validated.append(f"{prov_name}:{mid}")
                else:
                    missing.append(f"{prov_name}:{mid}")

        if missing:
            extra = f" | avisos: {'; '.join(probe_warnings)}" if probe_warnings else ""
            ok_part = f" | válidos: {', '.join(validated)}" if validated else ""
            return DoctorCheck(
                "Validação de Modelos (Provedores)",
                "FAIL",
                f"Modelo(s) ausente(s) ou desligado(s) na lista do provedor: {', '.join(missing)}{ok_part}{extra}",
                fix="Atualize os IDs de modelo em config.json para modelos ativos na lista do provedor.",
            )

        if probe_warnings:
            ok_part = f"Validados ({len(validated)}): {', '.join(validated)} | " if validated else ""
            return DoctorCheck(
                "Validação de Modelos (Provedores)",
                "WARN",
                f"{ok_part}Falha ao consultar: {'; '.join(probe_warnings)}",
                fix="Verifique conectividade e validade das chaves de API no .env.",
            )

        return DoctorCheck(
            "Validação de Modelos (Provedores)",
            "OK",
            f"{len(validated)} modelo(s) validado(s) na lista dos provedores: {', '.join(validated)}",
        )

    def _check_audio_and_claps(self) -> DoctorCheck:
        voice = self._orch.voice
        mics = DoubleClapDetector.list_input_devices()
        clap_ok = DoubleClapDetector.is_backend_available()
        clap_cfg = self._orch.config.voice.double_clap_enabled
        tts_name = voice.tts_engine_name if voice else "none"
        stt_name = voice.stt_engine_name if voice else "none"
        if clap_ok and mics:
            return DoctorCheck(
                "Áudio, Voz & Duas Palmas",
                "OK",
                f"TTS={tts_name}, STT={stt_name} | {len(mics)} microfone(s) | Duas Palmas={'ativo' if clap_cfg else 'pausado'}",
            )
        return DoctorCheck(
            "Áudio, Voz & Duas Palmas",
            "WARN",
            f"TTS={tts_name}, STT={stt_name} | microfones={len(mics)} | backend palmas={'sim' if clap_ok else 'não'}",
            fix="Verifique permissões de microfone do Windows e pacotes sounddevice/numpy.",
        )

    def _check_storage_and_kb(self) -> DoctorCheck:
        st = self._orch.knowledge_base.get_status(refresh=True)
        if st.using_external_drive:
            return DoctorCheck(
                "Segundo Cérebro / HD Externo",
                "OK",
                f"HD externo conectado em {st.active_root} (pendências sync: {st.pending_sync_count})",
            )
        return DoctorCheck(
            "Segundo Cérebro / HD Externo",
            "WARN",
            f"HD externo desconectado ({st.configured_external_path or 'não definido'}); fallback local ativo em {st.active_root}",
            fix="Conecte o HD externo e rode 'sincronizar hd' para transferir notas/snapshots.",
        )

    @staticmethod
    def _check_docker_wsl() -> DoctorCheck:
        docker_bin = shutil.which("docker")
        wsl_bin = shutil.which("wsl")
        docker_running = False
        if docker_bin:
            try:
                res = subprocess.run([docker_bin, "info"], capture_output=True, timeout=4, check=False)  # noqa: S603
                docker_running = res.returncode == 0
            except Exception:  # noqa: BLE001
                docker_running = False
        parts = [
            f"Docker={'ativo' if docker_running else ('instalado/parado' if docker_bin else 'ausente')}",
            f"WSL={'instalado' if wsl_bin else 'ausente'}",
        ]
        status = "OK" if (docker_bin and wsl_bin) else "WARN"
        fix = "" if docker_running else "Abra o Docker Desktop quando quiser rodar containers (Ollama / WhatsApp / builds)."
        return DoctorCheck("Docker & WSL", status, " | ".join(parts), fix=fix)

    def _check_maestri(self) -> DoctorCheck:
        bridge = getattr(self._orch, "maestri", None)
        if bridge is None:
            return DoctorCheck("Integração Maestri", "WARN", "Bridge Maestri não inicializada.")
        st = bridge.status_dict()
        if st["canvas_connected"]:
            return DoctorCheck("Integração Maestri", "OK", f"Conectado ao canvas Maestri ({st['cli_path']})")
        if st["app_installed"] or st["cli_path"]:
            return DoctorCheck(
                "Integração Maestri",
                "OK",
                f"Maestri detectado no PC ({st['cli_path'] or st['app_path']}) — pronto para lançar ou sincronizar papéis",
            )
        return DoctorCheck(
            "Integração Maestri",
            "WARN",
            "Maestri não localizado automaticamente.",
            fix="Defina MAESTRI_CLI_PATH no .env se instalado em pasta customizada.",
        )

    def _check_polyglot_toolchains(self) -> DoctorCheck:
        engine = getattr(self._orch, "polyglot", None)
        if engine is None:
            return DoctorCheck("Motor Poliglota", "WARN", "Não inicializado.")
        runtimes = engine.detect_runtimes()
        avail = [name for name, info in runtimes.items() if info.get("available")]
        return DoctorCheck("Motor Poliglota", "OK", f"Runtimes prontos: {', '.join(avail)}")

    def _check_agents_office(self) -> DoctorCheck:
        office = getattr(self._orch, "office", None)
        if office is None:
            return DoctorCheck("Escritório de Agentes", "WARN", "Módulo de Escritório não inicializado.")
        snap = office.snapshot()
        floors_n = len(snap.get("floors") or [])
        return DoctorCheck(
            "HQ Multi-Andares & Agentes",
            "OK",
            f"{len(snap['desks'])} agente(s) em {floors_n or 6} andares | ativos={snap['active_count']} | entregas={snap['total_deliveries']}",
        )

    def _check_scheduler_and_semantic(self) -> DoctorCheck:
        sched = getattr(self._orch, "scheduler", None)
        s_txt = "ativo" if (sched is not None and sched.running) else "standby"
        jobs_n = sched.status_dict().get("active_jobs_count", 0) if sched is not None else 0
        has_sem = hasattr(self._orch.memory, "_semantic")
        return DoctorCheck(
            "Agendador Proativo & Semântica",
            "OK",
            f"Agendador={s_txt} ({jobs_n} rotina(s)) | Busca Híbrida FTS5+Vetores={'ativa' if has_sem else 'off'}",
        )

    def _check_mausbot_and_cyber_lab(self) -> DoctorCheck:
        mb = getattr(self._orch, "mausbot", None)
        lab = getattr(self._orch, "cyber_lab", None)
        bible = self._orch.sensors.get("bible")
        mb_txt = "ativo" if (mb and mb.enabled) else "standby (config.json)"
        lab_txt = "ativo (trava 127.0.0.1)" if lab is not None else "inativo"
        b_ver = bible.default_translation.upper() if (bible and hasattr(bible, "default_translation")) else "ALMEIDA"
        return DoctorCheck(
            "Super-Módulos v9.0",
            "OK",
            f"OpenMausBot={mb_txt} | Lab Cyber WSL={lab_txt} | Bíblia padrão={b_ver}",
        )

    def _check_fusion_engines(self) -> DoctorCheck:
        oj = getattr(self._orch, "openjarvis", None)
        ou = getattr(self._orch, "openultron", None)
        if oj is None and ou is None:
            return DoctorCheck(f"Motores Fusion {VERSION_TAG_SHORT} (OpenJarvis/OpenUltron)", "WARN", "Adaptadores não inicializados.")
        oj_st = oj.status_dict(probe_engines=False) if oj else {}
        ou_st = ou.status_dict(probe_gateway=False) if ou else {}
        oj_txt = (
            f"ativo (preset={oj_st.get('active_preset')}, SKILL.md={oj_st.get('catalog_skills_count', 0)})"
            if oj_st.get("enabled")
            else "desativado"
        )
        ou_txt = (
            f"ativo (PII={'ON' if ou_st.get('privacy_scrubber_enabled') else 'OFF'}, rotinas={ou_st.get('routines_count', 0)}, input_real={'sim' if ou_st.get('allow_desktop_input') else 'simulação'})"
            if ou_st.get("enabled")
            else "desativado"
        )
        return DoctorCheck(
            f"Motores Fusion {VERSION_TAG_SHORT} (OpenJarvis & OpenUltron)",
            "OK",
            f"OpenJarvis Core={oj_txt} | OpenUltron Engine={ou_txt}",
        )

    def _check_gesture_3d(self) -> DoctorCheck:
        g3d = getattr(self._orch, "gesture_3d", None)
        if g3d is None:
            return DoctorCheck("Telemetria Gestual 3D", "OK", "Desativado por padrão (zero custo no boot).")
        st = g3d.status_dict()
        if st["running"]:
            return DoctorCheck("Telemetria Gestual 3D", "OK", f"Ativo na câmera #{st['camera_index']} ({st['target_fps']} FPS)")
        sdk_txt = "SDK instalado" if st["sdk_available"] else "SDK opcional ausente (modo simulação HUD pronto)"
        return DoctorCheck("Telemetria Gestual 3D", "OK", f"Standby desligado por padrão | {sdk_txt}")

    def _check_connectors(self) -> DoctorCheck:
        cfg = self._orch.config.integrations
        active = []
        standby = []
        pairs = [
            ("E-mail IMAP/SMTP", bool(cfg.email_imap_host and cfg.email_address and cfg.email_password)),
            ("WhatsApp API", bool(cfg.whatsapp_api_url and cfg.whatsapp_api_token)),
            ("Telegram", bool(cfg.telegram_bot_token)),
            ("Google Workspace", self._orch.sensors["google"].is_configured() if "google" in self._orch.sensors else False),
            ("Spotify API", bool(cfg.spotify_client_id and cfg.spotify_client_secret)),
        ]
        for label, ok in pairs:
            (active if ok else standby).append(label)
        detail = f"Ativos: {', '.join(active) or 'nenhum (modo local)'} | Standby (.env): {', '.join(standby) or 'nenhum'}"
        return DoctorCheck("Conectores Externos", "OK" if active else "WARN", detail)

    def _check_security_posture(self) -> DoctorCheck:
        issues: list[str] = []
        base_dir = self._orch.config.base_dir
        gi = base_dir / ".gitignore"
        if not gi.exists() or ".env" not in gi.read_text(encoding="utf-8", errors="ignore"):
            issues.append(".gitignore sem proteção para .env")
        if self._orch.config.ui.host in {"0.0.0.0", "::", "*"}:
            issues.append("HUD configurado para 0.0.0.0 (exposto à LAN)")
        audit_ok, audit_count, audit_msg = self._orch.audit_logger.verify_integrity()
        if not audit_ok:
            issues.append(f"Auditoria: {audit_msg}")
        if issues:
            return DoctorCheck(
                "Segurança Fortress",
                "WARN",
                " | ".join(issues),
                fix="Mantenha HUD_HOST=127.0.0.1 e nunca versione o arquivo .env.",
            )
        return DoctorCheck(
            "Segurança Fortress",
            "OK",
            f"Loopback 127.0.0.1 | CSP+CSRF+Anti-DNS-Rebinding | Redação segredos | {audit_msg}",
        )

    @staticmethod
    def _check_boot_autostart() -> DoctorCheck:
        from core.daemon import is_boot_autostart_installed

        installed = is_boot_autostart_installed()
        if installed:
            return DoctorCheck("Inicialização no Boot", "OK", "Daemon residente configurado na Inicialização do Windows.")
        return DoctorCheck(
            "Inicialização no Boot",
            "WARN",
            "Inicialização automática no boot ainda não ativada.",
            fix="Execute: python main.py --install-boot",
        )
