"""Motor do Laboratório de Cibersegurança integrado ao WSL & Docker (Blue Team + OWASP Educacional).

Escopo ético e seguro:
- Blue Team (Defesa): auditoria de portas locais, postura de containers Docker locais, integridade de logs SHA-256,
  análise defensiva de headers HTTP em localhost e auditoria estática de código local;
- Red Team Educacional (AppSec & Threat Modeling): guia conceitual passo a passo do OWASP Top 10 (como cada classe
  de vulnerabilidade nasce no código, código vulnerável vs. corrigido e detecção Blue Team), SEM gerar payloads
  funcionais de exploração nem executar ferramentas ofensivas de ataque;
- Trava obrigatória `LabTargetGuard`: bloqueia qualquer IP/domínio externo com registro em `AuditLogger`.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from core.logging_config import AuditLogger
from core.models import local_now
from core.security import is_sensitive_filename
from integrations.cyber_lab.guard import LabTargetGuard

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Padrões estáticos defensivos (estilo Bandit/Semgrep educacional) para auditoria de código local
_STATIC_AUDIT_RULES: tuple[tuple[str, str, str, re.Pattern[str]], ...] = (
    ("ALTA", "code_eval", "Uso de eval()/exec() dinâmico pode abrir execução arbitrária.", re.compile(r"\b(?:eval|exec)\s*\(")),
    ("ALTA", "shell_true", "subprocess com shell=True expõe a command injection se houver input dinâmico.", re.compile(r"\bshell\s*=\s*True\b")),
    ("ALTA", "hardcoded_secret", "Possível chave/senha hardcoded no código-fonte.", re.compile(r"(?i)(?:api_key|password|secret|token)\s*=\s*['\"][A-Za-z0-9_\-]{12,}['\"]")),
    ("MEDIA", "raw_innerhtml", "Atribuição direta a innerHTML exige sanitização/escape prévio contra XSS.", re.compile(r"\.innerHTML\s*=")),
    ("MEDIA", "insecure_http", "Endpoint HTTP sem TLS; prefira HTTPS fora de localhost.", re.compile(r"http://(?!127\.0\.0\.1|localhost)")),
    ("MEDIA", "yaml_unsafe_load", "yaml.load sem SafeLoader pode desserializar objetos arbitrários.", re.compile(r"\byaml\.load\s*\(")),
)

# Currículo Educacional Conceitual OWASP Top 10 & Threat Modeling (Zero payloads ofensivos)
OWASP_EDUCATIONAL_MODULES: dict[str, dict[str, Any]] = {
    "access_control": {
        "id": "A01:2021",
        "title": "Broken Access Control (Falha de Controle de Acesso)",
        "category": "OWASP Top 10",
        "how_it_happens": (
            "Ocorre quando endpoints ou recursos confiam apenas na ocultação da UI ou em IDs enviados pelo cliente "
            "(IDOR / elevação de privilégio) sem validar no servidor se o usuário autenticado tem permissão sobre aquele recurso."
        ),
        "vulnerable_pattern": "GET /api/invoices/{id}  -> busca direto no banco sem conferir owner_id == current_user.id",
        "secure_pattern": "Sempre derive a identidade da sessão/JWT no servidor e aplique policy explícita (RBAC/ABAC) + negação por padrão (fail-closed).",
        "blue_team_detection": "Monitore picos de HTTP 403/404 sequenciais em IDs numéricos, acessos fora de perfil e alterações de role em trilhas de auditoria.",
        "lab_checklist": [
            "Confirmar que todas as rotas mutantes e GETs sensíveis exigem token de sessão válido.",
            "Validar política fail-closed quando listas de permissão estiverem vazias.",
            "Testar acesso cruzado entre perfis em ambiente de laboratório local com testes unitários.",
        ],
    },
    "injection": {
        "id": "A03:2021",
        "title": "Injection (SQL, Command & Prompt Injection)",
        "category": "OWASP Top 10",
        "how_it_happens": (
            "Nasce quando dados não confiáveis fornecidos pelo usuário (ou por fontes externas como web/e-mail) são "
            "concatenados diretamente em instruções interpretadas por banco de dados, shell do sistema ou prompt de LLM."
        ),
        "vulnerable_pattern": "cursor.execute(f\"SELECT * FROM users WHERE name = '{user_input}'\")  |  subprocess.run(cmd, shell=True)",
        "secure_pattern": "Use exclusivamente queries parametrizadas ('?' / ':param'), listas de argumentos (shell=False), allowlists estritas e isolamento de conteúdo externo (taint firewall).",
        "blue_team_detection": "Alerte em erros de sintaxe SQL/shell em logs de aplicação, tentativas de escape e acionamento do firewall anti-prompt-injection.",
        "lab_checklist": [
            "Auditar consultas SQL garantindo 100% de placeholders parametrizados.",
            "Substituir qualquer subprocess shell=True por vetor de argumentos + validação de caminho.",
            "Envolver dados externos ao LLM com delimitadores de dados não confiáveis.",
        ],
    },
    "xss_csp": {
        "id": "A03/XSS",
        "title": "Cross-Site Scripting (XSS) & Content-Security-Policy",
        "category": "AppSec Web",
        "how_it_happens": (
            "Acontece quando conteúdo dinâmico (de APIs, banco ou URL) é inserido no DOM como HTML interpretável "
            "(innerHTML / document.write) sem escape adequado de caracteres especiais."
        ),
        "vulnerable_pattern": "card.innerHTML = `<div>${apiData.title}</div>`  (sem escape e sem CSP restritiva)",
        "secure_pattern": "Prefira textContent / createElement; quando HTML for inevitável, escape &, <, >, \", ' e aplique CSP forte (script-src 'self'; object-src 'none'; frame-ancestors 'none').",
        "blue_team_detection": "Audite headers HTTP (CSP, X-Content-Type-Options: nosniff), reporte violações CSP e inspecione usos de innerHTML via análise estática.",
        "lab_checklist": [
            "Verificar header Content-Security-Policy em http://127.0.0.1:<porta>.",
            "Revisar todos os pontos com innerHTML no frontend garantindo escape completo.",
            "Validar esquemas de URL (apenas http:// e https://) antes de renderizar links.",
        ],
    },
    "misconfig": {
        "id": "A05:2021",
        "title": "Security Misconfiguration & Hardening de Containers Docker",
        "category": "Infraestrutura & Lab WSL",
        "how_it_happens": (
            "Inclui serviços expostos em 0.0.0.0 sem necessidade, portas de debug abertas, containers rodando como root "
            "ou com --privileged, ausência de headers de segurança e arquivos .env versionados."
        ),
        "vulnerable_pattern": "docker run -p 0.0.0.0:8080:80 --privileged ...  |  HUD_HOST=0.0.0.0",
        "secure_pattern": "Faça bind estrito em 127.0.0.1 (ex.: -p 127.0.0.1:8080:80), use usuário não-root no container, read-only rootfs quando possível e .gitignore protegendo segredos.",
        "blue_team_detection": "Execute auditoria periódica de portas em escuta (`ss -tuln` / `docker ps`) e verifique containers com privilégios elevados.",
        "lab_checklist": [
            "Rodar auditoria Blue Team de portas locais e containers Docker no WSL.",
            "Garantir que containers de estudo (ex.: Juice Shop / DVWA) estejam vinculados apenas a 127.0.0.1.",
            "Validar headers de segurança HTTP e integridade da trilha de auditoria.",
        ],
    },
    "ssrf": {
        "id": "A10:2021",
        "title": "Server-Side Request Forgery (SSRF)",
        "category": "OWASP Top 10",
        "how_it_happens": (
            "Ocorre quando o servidor aceita uma URL externa e faz requisições HTTP sem restringir esquema, redirects "
            "ou endereços internos/privados (loopback, RFC1918, metadados de nuvem 169.254.169.254)."
        ),
        "vulnerable_pattern": "urlopen(user_provided_url)  sem validar esquema, IP resolvido nem redirects.",
        "secure_pattern": "Valide esquema (apenas https/http), bloqueie IPs não-globais (loopback, privados, link-local, CGNAT), revalide cada redirect e prefira allowlists de domínios.",
        "blue_team_detection": "Monitore conexões de saída originadas de serviços web para ranges privados ou portas administrativas internas.",
        "lab_checklist": [
            "Confirmar proteção anti-SSRF em ResilientHttpClient e redirects.",
            "Confirmar que a trava LabTargetGuard impede qualquer alvo externo fora de loopback.",
        ],
    },
    "auth_csrf": {
        "id": "A07/CSRF",
        "title": "Falhas de Autenticação, Sessão & CSRF",
        "category": "OWASP Top 10",
        "how_it_happens": (
            "Sessões sem proteção CSRF, cookies sem HttpOnly/SameSite=Strict, ausência de rate-limiting ou "
            "validação fraca de Host/Origin permitem que páginas maliciosas forjem ações autenticadas no navegador."
        ),
        "vulnerable_pattern": "POST /api/action aceitando apenas cookie sem SameSite, sem validação de Origin/Host e sem token anti-CSRF.",
        "secure_pattern": "Exija cabeçalho Host exato (anti-DNS-Rebinding), valide Origin/Sec-Fetch-Site, use cookies HttpOnly + SameSite=Strict, token criptográfico 256-bit (hmac.compare_digest) e rate-limit com lockout.",
        "blue_team_detection": "Acompanhe contador de bloqueios CSRF/Host, tentativas 401/403 repetidas e eventos de lockout.",
        "lab_checklist": [
            "Checar headers Set-Cookie (HttpOnly; SameSite=Strict) e validação X-Jarvis-Token.",
            "Verificar rate-limit e lockout ativos no servidor local.",
        ],
    },
}


class CyberSecurityLabEngine:
    """Orquestra auditorias Blue Team reais no host/WSL/Docker e mentoria AppSec/OWASP em Lab Local."""

    def __init__(
        self,
        base_dir: Path,
        audit_logger: AuditLogger,
        wsl_distro: str = "",
        dry_run: bool = False,
    ) -> None:
        self._base_dir = base_dir.resolve()
        self._audit = audit_logger
        self._wsl_distro = (wsl_distro or "").strip()
        self._dry_run = bool(dry_run)
        self._logger = logging.getLogger("jarvis.integrations.cyber_lab")

    def environment_status(self) -> dict[str, Any]:
        """Inspeciona status defensivo do WSL, Docker e containers locais (somente leitura)."""
        wsl_bin = shutil.which("wsl")
        docker_bin = shutil.which("docker")

        distros: list[str] = []
        if wsl_bin and not self._dry_run:
            try:
                res = subprocess.run(  # noqa: S603
                    [wsl_bin, "-l", "-q"],
                    capture_output=True,
                    timeout=4,
                    check=False,
                    creationflags=_CREATE_NO_WINDOW,
                )
                if res.returncode == 0:
                    raw = res.stdout.decode("utf-16-le", errors="ignore") or res.stdout.decode("utf-8", errors="ignore")
                    distros = [line.strip().replace("\x00", "") for line in raw.splitlines() if line.strip().replace("\x00", "")]
            except Exception:  # noqa: BLE001
                distros = []

        docker_running = False
        containers: list[dict[str, Any]] = []
        hardening_warnings: list[str] = []
        if docker_bin and not self._dry_run:
            try:
                ps = subprocess.run(  # noqa: S603
                    [docker_bin, "ps", "--format", "{{.Names}}|{{.Image}}|{{.Status}}|{{.Ports}}"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=4,
                    check=False,
                    creationflags=_CREATE_NO_WINDOW,
                )
                if ps.returncode == 0:
                    docker_running = True
                    for line in (ps.stdout or "").splitlines():
                        parts = [p.strip() for p in line.split("|")]
                        if len(parts) >= 4 and parts[0]:
                            cname, cimg, cstat, cports = parts[0], parts[1], parts[2], parts[3]
                            exposed_all = "0.0.0.0:" in cports or ":::" in cports
                            is_lab = any(k in f"{cname} {cimg}".lower() for k in ("dvwa", "juice", "bwapp", "webgoat", "lab"))
                            if exposed_all:
                                hardening_warnings.append(
                                    f"Container '{cname}' expõe porta em 0.0.0.0 ({cports}); prefira bind 127.0.0.1 em ambiente de lab."
                                )
                            containers.append(
                                {
                                    "name": cname,
                                    "image": cimg,
                                    "status": cstat,
                                    "ports": cports,
                                    "exposed_lan": exposed_all,
                                    "is_lab_target": is_lab,
                                }
                            )
            except Exception:  # noqa: BLE001
                docker_running = False

        return {
            "wsl_installed": bool(wsl_bin),
            "wsl_distros": distros,
            "docker_installed": bool(docker_bin),
            "docker_running": docker_running,
            "containers": containers,
            "hardening_warnings": hardening_warnings,
            "guard_policy": "STRICT_LOOPBACK_ONLY (127.0.0.1 / localhost / ::1)",
            "checked_at": local_now().isoformat(timespec="seconds"),
        }

    # ------------------------------------------------------------------
    # BLUE TEAM (DEFESA REAL NO HOST / WSL / DOCKER)
    # ------------------------------------------------------------------
    def audit_local_ports(self, limit: int = 25) -> dict[str, Any]:
        """Auditoria Blue Team somente leitura das portas TCP em escuta na máquina local."""
        ports: list[dict[str, Any]] = []
        exposed_count = 0
        source = "psutil"

        if not self._dry_run:
            try:
                import psutil  # type: ignore[import-not-found]

                seen: set[tuple[str, int]] = set()
                for conn in psutil.net_connections(kind="tcp"):
                    if conn.status != "LISTEN" or not conn.laddr:
                        continue
                    ip = str(conn.laddr.ip)
                    port = int(conn.laddr.port)
                    key = (ip, port)
                    if key in seen:
                        continue
                    seen.add(key)
                    is_loopback = ip in {"127.0.0.1", "::1"}
                    if not is_loopback:
                        exposed_count += 1
                    proc_name = ""
                    if conn.pid:
                        try:
                            proc_name = psutil.Process(conn.pid).name()
                        except Exception:  # noqa: BLE001
                            proc_name = f"pid:{conn.pid}"
                    ports.append(
                        {
                            "address": ip,
                            "port": port,
                            "scope": "loopback" if is_loopback else "exposed_lan",
                            "process": proc_name or "sistema",
                            "risk": "BAIXO" if is_loopback else "ATENÇÃO",
                        }
                    )
                ports.sort(key=lambda x: (0 if x["scope"] != "loopback" else 1, x["port"]))
            except Exception:  # noqa: BLE001
                source = "wsl_ss_fallback"
                wsl_bin = shutil.which("wsl")
                if wsl_bin:
                    try:
                        res = subprocess.run(  # noqa: S603
                            [wsl_bin, "ss", "-tuln"],
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            timeout=5,
                            check=False,
                            creationflags=_CREATE_NO_WINDOW,
                        )
                        for line in (res.stdout or "").splitlines()[1:]:
                            cols = line.split()
                            if len(cols) >= 5 and ":" in cols[4]:
                                addr, p_str = cols[4].rsplit(":", 1)
                                if p_str.isdigit():
                                    is_lb = addr in {"127.0.0.1", "[::1]", "::1"}
                                    if not is_lb:
                                        exposed_count += 1
                                    ports.append(
                                        {
                                            "address": addr,
                                            "port": int(p_str),
                                            "scope": "loopback" if is_lb else "exposed_lan",
                                            "process": cols[0],
                                            "risk": "BAIXO" if is_lb else "ATENÇÃO",
                                        }
                                    )
                    except Exception:  # noqa: BLE001
                        pass

        self._audit.record(
            action="cyber_lab_blue_ports",
            target="localhost",
            status="dry_run" if self._dry_run else "success",
            details=f"portas={len(ports)} expostas={exposed_count} src={source}",
        )
        return {
            "ok": True,
            "agent": "blue_team",
            "source": source,
            "total_listening": len(ports),
            "exposed_non_loopback": exposed_count,
            "ports": ports[: max(1, limit)],
            "recommendation": (
                "Prefira bind em 127.0.0.1 para serviços locais/dev e revise serviços marcados como ATENÇÃO."
                if exposed_count > 0
                else "Excelente postura: todas as portas auditadas estão restritas ao loopback local."
            ),
        }

    def audit_local_http_headers(self, target_url: str) -> dict[str, Any]:
        """Auditoria defensiva de headers HTTP de segurança EXCLUSIVAMENTE em alvos localhost/loopback."""
        allowed, normalized_or_err = LabTargetGuard.validate_http_target(target_url)
        if not allowed:
            self._audit.record(
                action="cyber_lab_external_target_blocked",
                target=str(target_url)[:120],
                status="security_blocked",
                details=normalized_or_err,
            )
            return {
                "ok": False,
                "blocked": True,
                "agent": "blue_team",
                "message": normalized_or_err,
            }

        if self._dry_run:
            return {
                "ok": True,
                "blocked": False,
                "agent": "blue_team",
                "target": normalized_or_err,
                "score": 100,
                "checks": [],
                "message": f"[dry-run] Auditaria headers defensivos de {normalized_or_err}.",
            }

        expected_headers = (
            ("Content-Security-Policy", "Previne XSS e injeção de scripts externos."),
            ("X-Frame-Options", "Previne Clickjacking (DENY / SAMEORIGIN)."),
            ("X-Content-Type-Options", "Impede MIME-sniffing (nosniff)."),
            ("Referrer-Policy", "Evita vazamento de URLs internas no Referer."),
            ("Permissions-Policy", "Restringe câmera, microfone e APIs sensíveis do navegador."),
        )
        req = Request(normalized_or_err, headers={"User-Agent": "JARVIS-BlueTeam-Auditor/9.0"}, method="GET")
        headers_lower: dict[str, str] = {}
        status_code = 0
        try:
            with urlopen(req, timeout=5) as resp:  # noqa: S310 — validado estritamente para loopback
                status_code = int(getattr(resp, "status", 200))
                headers_lower = {k.lower(): v for k, v in resp.headers.items()}
        except HTTPError as exc:
            status_code = int(exc.code)
            headers_lower = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
            try:
                exc.close()
            except Exception:  # noqa: BLE001
                pass
        except (URLError, OSError) as exc:
            return {
                "ok": False,
                "blocked": False,
                "agent": "blue_team",
                "target": normalized_or_err,
                "message": f"Serviço local inacessível em {normalized_or_err}: {exc}",
            }

        checks: list[dict[str, Any]] = []
        present = 0
        for h_name, why in expected_headers:
            val = headers_lower.get(h_name.lower(), "")
            ok_h = bool(val)
            if ok_h:
                present += 1
            checks.append({"header": h_name, "present": ok_h, "value": val[:120], "purpose": why})

        score = int(round((present / len(expected_headers)) * 100))
        self._audit.record(
            action="cyber_lab_blue_headers",
            target=normalized_or_err,
            status="success",
            details=f"http={status_code} score={score}/100",
        )
        return {
            "ok": True,
            "blocked": False,
            "agent": "blue_team",
            "target": normalized_or_err,
            "http_status": status_code,
            "score": score,
            "checks": checks,
            "message": f"Auditoria defensiva em {normalized_or_err} (HTTP {status_code}): pontuação {score}/100 ({present}/{len(expected_headers)} headers).",
        }

    def audit_logs_and_hardening(self) -> dict[str, Any]:
        """Verifica integridade SHA-256 dos logs de auditoria, alertas recentes e checklist de hardening."""
        ok_chain, count, chain_msg = self._audit.verify_integrity()
        recent = self._audit.recent(limit=30)
        alerts = [r for r in recent if "block" in str(r.get("status", "")).lower() or "alert" in str(r.get("action", "")).lower()]

        env_status = self.environment_status()
        checklist = [
            {"item": "Trilha de Auditoria SHA-256", "status": "OK" if ok_chain else "ALERTA", "detail": chain_msg},
            {"item": "Trava Anti-Alvo Externo (LabTargetGuard)", "status": "OK", "detail": "Somente 127.0.0.1 / localhost / ::1"},
            {"item": "WSL Integrado", "status": "OK" if env_status["wsl_installed"] else "WARN", "detail": ", ".join(env_status["wsl_distros"]) or ("instalado" if env_status["wsl_installed"] else "não detectado")},
            {"item": "Docker Lab Local", "status": "OK" if env_status["docker_running"] else "WARN", "detail": f"{len(env_status['containers'])} container(s) ativo(s)" if env_status["docker_running"] else "Docker parado/ausente"},
        ]
        for w in env_status["hardening_warnings"]:
            checklist.append({"item": "Hardening Container", "status": "WARN", "detail": w})

        return {
            "ok": True,
            "agent": "blue_team",
            "audit_chain_ok": ok_chain,
            "audit_records": count,
            "recent_security_alerts": alerts[-10:],
            "checklist": checklist,
            "environment": env_status,
        }

    def audit_static_code_hygiene(self, relative_path: str) -> dict[str, Any]:
        """Análise estática defensiva (estilo Bandit/linter educacional) de um arquivo local do repositório."""
        clean = (relative_path or "").strip().replace("\\", "/")
        target = (self._base_dir / clean).resolve()
        if not target.is_relative_to(self._base_dir) or not target.exists() or not target.is_file():
            return {"ok": False, "agent": "blue_team", "message": f"Arquivo local não encontrado dentro do projeto: '{relative_path}'."}
        if is_sensitive_filename(target.name, target.suffix, target.parts):
            return {"ok": False, "agent": "blue_team", "message": f"Arquivo '{target.name}' protegido contra leitura pelo Fortress Guard."}

        findings: list[dict[str, Any]] = []
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        for line_no, line in enumerate(lines, start=1):
            for sev, rule_id, desc, pat in _STATIC_AUDIT_RULES:
                if pat.search(line):
                    findings.append({"line": line_no, "severity": sev, "rule": rule_id, "detail": desc})
        return {
            "ok": True,
            "agent": "blue_team",
            "file": str(target.relative_to(self._base_dir)).replace("\\", "/"),
            "lines_scanned": len(lines),
            "findings_count": len(findings),
            "findings": findings[:40],
            "message": f"Análise estática em '{clean}': {len(findings)} ponto(s) de revisão encontrados em {len(lines)} linhas.",
        }

    # ------------------------------------------------------------------
    # RED TEAM EDUCACIONAL (OWASP TOP 10 & THREAT MODELING CONCEITUAL)
    # ------------------------------------------------------------------
    def get_red_team_lesson(self, topic: str = "injection", target_url: str | None = None) -> dict[str, Any]:
        """Entrega lição estruturada de Threat Modeling & OWASP (conceitual + defesa; zero payloads ofensivos)."""
        # Se o usuário passou um alvo opcional, aplica trava obrigatória contra alvos externos!
        target_posture: dict[str, Any] | None = None
        if target_url and target_url.strip():
            allowed, err_or_url = LabTargetGuard.validate_http_target(target_url)
            if not allowed:
                self._audit.record(
                    action="cyber_lab_external_target_blocked",
                    target=str(target_url)[:120],
                    status="security_blocked",
                    details=err_or_url,
                )
                return {
                    "ok": False,
                    "blocked": True,
                    "agent": "red_team",
                    "message": err_or_url,
                }
            target_posture = self.audit_local_http_headers(err_or_url)

        norm = re.sub(r"[^a-z0-9_]+", " ", (topic or "").strip().lower()).strip()
        aliases = {
            "sqli": "injection",
            "sql": "injection",
            "sql injection": "injection",
            "command injection": "injection",
            "prompt injection": "injection",
            "idor": "access_control",
            "acesso": "access_control",
            "broken access": "access_control",
            "xss": "xss_csp",
            "csp": "xss_csp",
            "docker": "misconfig",
            "hardening": "misconfig",
            "container": "misconfig",
            "misconfiguration": "misconfig",
            "ssrf": "ssrf",
            "csrf": "auth_csrf",
            "auth": "auth_csrf",
            "autenticacao": "auth_csrf",
        }
        chosen_key = aliases.get(norm, norm)
        if chosen_key not in OWASP_EDUCATIONAL_MODULES:
            for alias_k, target_k in aliases.items():
                if alias_k in norm:
                    chosen_key = target_k
                    break
        if chosen_key not in OWASP_EDUCATIONAL_MODULES:
            chosen_key = "injection"

        lesson = OWASP_EDUCATIONAL_MODULES[chosen_key]
        self._audit.record(
            action="cyber_lab_red_education",
            target=chosen_key,
            status="success",
            details=f"OWASP/Threat Modeling educacional ({lesson['id']}).",
        )
        return {
            "ok": True,
            "blocked": False,
            "agent": "red_team",
            "mode": "educational_threat_modeling_only",
            "lesson_key": chosen_key,
            "lesson": lesson,
            "available_topics": list(OWASP_EDUCATIONAL_MODULES.keys()),
            "local_target_posture": target_posture,
            "safety_note": (
                "Modo Educacional Ético: explica mecanismos conceituais, padrões de código seguro e detecção Blue Team "
                "sem gerar payloads ofensivos de exploração ou executar ataques."
            ),
        }

    def list_owasp_topics(self) -> list[dict[str, str]]:
        return [
            {"key": k, "id": v["id"], "title": v["title"], "category": v["category"]}
            for k, v in OWASP_EDUCATIONAL_MODULES.items()
        ]
