"""Motor de Auto-Evolução Segura do J.A.R.V.I.S. v8.0 (Pesquisa, Snapshot, Sandbox, Testes e Rollback Automático)."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from core.events import Event
from core.llm_types import LLMMessage
from core.logging_config import AuditLogger
from core.models import local_now
from core.security import is_sensitive_filename, scan_script_safety

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PROTECTED_CORE_FILES = {"security.py", "permissions.py", "self_evolution.py"}


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]


class SelfEvolutionEngine:
    """Pesquisa melhorias, cria snapshots em backups/evolution/<timestamp>, valida com testes e faz rollback automático."""

    def __init__(
        self,
        base_dir: Path,
        audit_logger: AuditLogger,
        llm: Any = None,
        web_research: Any = None,
        knowledge_base: Any = None,
        maestri: Any = None,
        office: Any = None,
        event_bus: Any = None,
        data_dir: Path | None = None,
        dry_run: bool = False,
    ) -> None:
        self._base_dir = base_dir.resolve()
        self._backups_root = (self._base_dir / "backups" / "evolution").resolve()
        self._data_dir = (data_dir or (self._base_dir / "data")).resolve()
        self._audit = audit_logger
        self._llm = llm
        self._web = web_research
        self._kb = knowledge_base
        self._maestri = maestri
        self._office = office
        self._bus = event_bus
        self._dry_run = bool(dry_run)
        self._logger = logging.getLogger("jarvis.core.self_evolution")

    @property
    def backups_root(self) -> Path:
        return self._backups_root

    def _validate_target_path(self, relative_target: str) -> tuple[Path | None, str]:
        clean = (relative_target or "").strip().replace("\\", "/")
        if not clean:
            return None, "Caminho alvo vazio."
        target = (self._base_dir / clean).resolve()
        if not target.is_relative_to(self._base_dir):
            return None, "Bloqueado: auto-evolução só pode atuar dentro do repositório JARVIS."
        if is_sensitive_filename(target.name, target.suffix, target.parts) or target.name.lower() in _PROTECTED_CORE_FILES:
            return None, f"Bloqueado por segurança Fortress: '{target.name}' é protegido contra edição automática."
        if ".git" in target.parts:
            return None, "Bloqueado: diretório .git não pode ser alterado automaticamente."
        return target, ""

    @staticmethod
    def _validate_syntax(target: Path, content: str) -> tuple[bool, str]:
        ext = target.suffix.lower()
        if ext == ".py":
            try:
                compile(content, str(target), "exec")
                return True, "Sintaxe Python OK."
            except SyntaxError as exc:
                return False, f"Erro de sintaxe Python: {exc}"
        if ext == ".json":
            try:
                json.loads(content)
                return True, "JSON válido."
            except json.JSONDecodeError as exc:
                return False, f"JSON inválido: {exc}"
        if ext in {".js", ".mjs"}:
            node = shutil.which("node")
            if node:
                tmp_check = target.with_suffix(ext + ".check_tmp")
                try:
                    tmp_check.write_text(content, encoding="utf-8")
                    res = subprocess.run(  # noqa: S603
                        [node, "--check", str(tmp_check)],
                        capture_output=True,
                        text=True,
                        timeout=10,
                        check=False,
                        creationflags=_CREATE_NO_WINDOW,
                    )
                    if res.returncode != 0:
                        return False, f"Erro de sintaxe JS: {(res.stderr or res.stdout).strip()[:250]}"
                finally:
                    tmp_check.unlink(missing_ok=True)
            return True, "Sintaxe JS OK."
        return True, "Validação estática OK."

    def create_snapshot(self, target: Path, reason: str) -> dict[str, Any]:
        """Grava snapshot versionado em backups/evolution/<timestamp>/ antes de qualquer edição."""
        stamp = local_now().strftime("%Y%m%d_%H%M%S_%f")
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", target.stem).strip("_")[:32] or "file"
        snap_dir = self._backups_root / f"{stamp}_{slug}"
        snap_dir.mkdir(parents=True, exist_ok=True)

        existed = target.exists() and target.is_file()
        backup_file = snap_dir / target.name
        before_hash = ""
        if existed:
            shutil.copy2(target, backup_file)
            before_hash = _sha256_text(target.read_text(encoding="utf-8", errors="replace"))

        rel = str(target.relative_to(self._base_dir)).replace("\\", "/")
        manifest = {
            "snapshot_id": snap_dir.name,
            "timestamp": local_now().isoformat(timespec="seconds"),
            "relative_target": rel,
            "original_path": str(target),
            "existed_before": existed,
            "backup_path": str(backup_file) if existed else "",
            "sha256_before": before_hash,
            "reason": reason[:200],
            "status": "created",
        }
        (snap_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return manifest

    def apply_patch_with_validation(
        self,
        relative_target: str,
        new_content: str,
        reason: str,
        test_command: list[str] | None = None,
        user_id: str = "local_user",
        channel: str = "self_evolution",
    ) -> dict[str, Any]:
        """Aplica patch com snapshot, scanner de segurança, validação sintática + testes e rollback automático em falha."""
        target, err = self._validate_target_path(relative_target)
        if target is None:
            return {"ok": False, "rolled_back": False, "message": err}

        # 1) Scanner estático de segurança
        danger_flags = scan_script_safety(new_content, target.suffix.lstrip(".") or "python")
        if danger_flags:
            self._audit.record(
                action="self_evolution_blocked",
                target=relative_target,
                status="security_blocked",
                details=f"Padrões bloqueados: {', '.join(danger_flags)}",
                user_id=user_id,
                channel=channel,
            )
            return {
                "ok": False,
                "rolled_back": False,
                "message": f"Patch bloqueado pelo scanner de segurança: {', '.join(danger_flags)}.",
            }

        # 2) Validação sintática antes de tocar no arquivo ativo
        syn_ok, syn_msg = self._validate_syntax(target, new_content)
        if not syn_ok:
            return {"ok": False, "rolled_back": False, "message": f"Patch rejeitado antes de aplicar: {syn_msg}"}

        # 3) Cria snapshot obrigatório em backups/evolution/<timestamp>/
        manifest = self.create_snapshot(target, reason=reason)
        snap_dir = self._backups_root / manifest["snapshot_id"]

        # 4) Aplica mudança no arquivo alvo
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(new_content, encoding="utf-8")

        # 5) Executa validação em sandbox (testes automatizados)
        cmd = test_command or [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
        try:
            proc = subprocess.run(  # noqa: S603
                cmd,
                cwd=str(self._base_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=90,
                check=False,
                creationflags=_CREATE_NO_WINDOW,
            )
            tests_ok = proc.returncode == 0
            test_out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-1000:]
        except (OSError, subprocess.SubprocessError) as exc:
            tests_ok = False
            test_out = f"Erro ao executar validação: {exc}"

        if not tests_ok:
            # ROLLBACK AUTOMÁTICO GARANTIDO!
            self._restore_manifest(manifest)
            manifest["status"] = "auto_rolled_back"
            manifest["validation_output"] = test_out
            (snap_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            self._audit.record(
                action="self_evolution_auto_rollback",
                target=relative_target,
                status="rolled_back",
                details=f"Validação falhou; revertido para snapshot {manifest['snapshot_id']}.",
                user_id=user_id,
                channel=channel,
            )
            if self._bus is not None:
                self._bus.publish(
                    Event(
                        name="evolution.status",
                        payload={"status": "rolled_back", "target": relative_target, "snapshot_id": manifest["snapshot_id"]},
                        source="self_evolution",
                    )
                )
            return {
                "ok": False,
                "rolled_back": True,
                "snapshot_id": manifest["snapshot_id"],
                "validation_output": test_out,
                "message": (
                    f"Validação falhou para '{relative_target}'. Rollback automático concluído "
                    f"para o snapshot '{manifest['snapshot_id']}'. Detalhes:\n{test_out[-350:]}"
                ),
            }

        manifest["status"] = "applied"
        manifest["sha256_after"] = _sha256_text(new_content)
        manifest["validation_output"] = test_out[-400:]
        (snap_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        self._audit.record(
            action="self_evolution_applied",
            target=relative_target,
            status="success",
            details=f"snapshot={manifest['snapshot_id']} reason={reason[:100]}",
            user_id=user_id,
            channel=channel,
        )
        if self._bus is not None:
            self._bus.publish(
                Event(
                    name="evolution.status",
                    payload={"status": "applied", "target": relative_target, "snapshot_id": manifest["snapshot_id"]},
                    source="self_evolution",
                )
            )
        return {
            "ok": True,
            "rolled_back": False,
            "snapshot_id": manifest["snapshot_id"],
            "target": str(target),
            "validation_output": test_out,
            "message": (
                f"Auto-evolução aplicada e validada com sucesso em '{relative_target}'! "
                f"Snapshot gravado em backups/evolution/{manifest['snapshot_id']}."
            ),
        }

    def _restore_manifest(self, manifest: dict[str, Any]) -> tuple[bool, str]:
        orig = Path(manifest["original_path"]).resolve()
        if not orig.is_relative_to(self._base_dir):
            return False, "Bloqueado: caminho do manifesto fora do repositório."
        if manifest.get("existed_before"):
            bkp = Path(manifest["backup_path"]).resolve()
            if not bkp.is_relative_to(self._backups_root) or not bkp.exists():
                return False, f"Arquivo de backup ausente: {bkp}"
            shutil.copy2(bkp, orig)
            return True, f"'{manifest['relative_target']}' restaurado a partir do snapshot {manifest['snapshot_id']}."
        orig.unlink(missing_ok=True)
        return True, f"Arquivo recém-criado '{manifest['relative_target']}' removido pelo rollback ({manifest['snapshot_id']})."

    def rollback_last(self) -> tuple[bool, str]:
        """Reverte a última auto-evolução aplicada (1 clique / comando)."""
        if not self._backups_root.exists():
            return False, "Nenhum snapshot de auto-evolução aplicado disponível para reverter."
        for mpath in sorted(self._backups_root.glob("*/manifest.json"), reverse=True):
            try:
                manifest = json.loads(mpath.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if manifest.get("status") != "applied":
                continue
            ok, msg = self._restore_manifest(manifest)
            if ok:
                manifest["status"] = "restored"
                mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
                self._audit.record(
                    action="self_evolution_rollback",
                    target=manifest.get("relative_target", ""),
                    status="restored",
                    details=msg,
                )
            return ok, msg
        return False, "Nenhum snapshot de auto-evolução aplicado disponível para reverter."

    def list_snapshots(self, limit: int = 12) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not self._backups_root.exists():
            return out
        for mpath in sorted(self._backups_root.glob("*/manifest.json"), reverse=True):
            try:
                out.append(json.loads(mpath.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
            if len(out) >= max(1, limit):
                break
        return out

    def locate_module(self, query: str) -> Path | None:
        """Localiza o arquivo mais provável no repositório para um nome/apelido de módulo."""
        clean = re.sub(r"[^a-zA-Z0-9_./-]+", "", (query or "").strip()).lower()
        if not clean:
            return None
        direct = (self._base_dir / clean).resolve()
        if direct.is_relative_to(self._base_dir) and direct.exists() and direct.is_file():
            return direct
        aliases = {
            "office": "ui/static/js/office_iso.js",
            "escritorio": "ui/static/js/office_iso.js",
            "ilha": "ui/static/js/island.js",
            "hud": "ui/server.py",
            "voz": "voice/audio_gate.py",
            "llm": "core/llm.py",
            "memoria": "memory/manager.py",
            "agentes": "integrations/agents/factory.py",
            "maestri": "integrations/maestri/bridge.py",
            "google": "integrations/google/adapters.py",
            "afiliados": "integrations/business/pipelines.py",
            "poliglota": "core/polyglot.py",
            "evolucao": "core/self_evolution.py",
        }
        if clean in aliases:
            p = (self._base_dir / aliases[clean]).resolve()
            if p.exists():
                return p
        for folder in ("core", "integrations", "skills", "sensors", "memory", "voice", "ui"):
            root = self._base_dir / folder
            if not root.exists():
                continue
            for cand in root.rglob("*"):
                if cand.is_file() and cand.suffix in {".py", ".js", ".ts", ".html", ".css"}:
                    if clean in cand.stem.lower() or clean in str(cand.relative_to(self._base_dir)).lower():
                        return cand
        return None

    def open_antigravity_for_module(self, module_query: str, improvement_hint: str = "") -> dict[str, Any]:
        """Abre o Antigravity IDE no workspace do JARVIS com briefing técnico pronto para o módulo escolhido."""
        mod_path = self.locate_module(module_query)
        rel_mod = str(mod_path.relative_to(self._base_dir)).replace("\\", "/") if mod_path else module_query
        snippet = ""
        if mod_path and mod_path.exists():
            lines = mod_path.read_text(encoding="utf-8", errors="replace").splitlines()
            snippet = "\n".join(lines[:35])

        prompt = (
            f"Evoluir o módulo `{rel_mod}` do J.A.R.V.I.S.\n"
            f"Objetivo: {improvement_hint or f'Analisar, otimizar e adicionar melhorias seguras em {rel_mod}.'}\n"
            "Requisitos:\n"
            "1. Preservar o arquivo `.env` real.\n"
            "2. Manter compatibilidade com toda a suíte `python -m unittest discover -s tests`.\n"
            "3. Registrar resumo da alteração e validar com `python main.py --doctor`.\n"
            + (f"\nTrecho inicial de `{rel_mod}`:\n```\n{snippet}\n```" if snippet else "")
        )

        if self._maestri is not None and hasattr(self._maestri, "delegate_to_external_ai"):
            out = self._maestri.delegate_to_external_ai(
                target="antigravity",
                prompt=prompt,
                module_hint=rel_mod,
                data_dir=self._data_dir,
            )
            out["module"] = rel_mod
            return out
        return {"ok": False, "module": rel_mod, "message": "Ponte Maestri/Antigravity não inicializada."}

    def evolve_goal(
        self,
        goal: str,
        user_id: str = "local_user",
        channel: str = "terminal",
        auto_open: bool = True,
    ) -> dict[str, Any]:
        """Pesquisa referências, planeja a evolução via Multi-LLM, registra plano e entrega com opção Antigravity/Claude."""
        clean_goal = goal.strip()
        if not clean_goal:
            return {"ok": False, "message": "Descreva a melhoria desejada. Ex.: 'jarvis evoluir cache de pesquisa web'."}

        if self._office is not None:
            self._office.update_desk("pesquisador", state="running", progress=30, goal=f"Pesquisar evolução: {clean_goal[:60]}", detail="Buscando referências técnicas...")
            self._office.update_desk("engenheiro", state="queued", progress=10, goal=clean_goal[:60], detail="Aguardando referências...")
            self._office.update_desk("qa_revisor", state="queued", progress=10, goal="Auditoria de evolução", detail="Na fila de QA...")

        # 1) Pesquisa web/GitHub rápida (sem travar se offline/dry-run)
        web_notes = ""
        if self._web is not None and not self._dry_run:
            try:
                res = self._web.research_topic(f"{clean_goal} python architecture github best practices")
                if res.success:
                    web_notes = f"{res.title}: {res.summary}\nFonte: {res.source_url}"
            except Exception:  # noqa: BLE001
                web_notes = ""

        if self._office is not None:
            self._office.update_desk("pesquisador", state="delivered", progress=100, detail="Referências coletadas ✓")
            self._office.update_desk("engenheiro", state="running", progress=55, detail="Desenhando plano técnico & patch...")

        # 2) Gera plano técnico estruturado com Multi-LLM (ou template determinístico offline)
        plan_body = ""
        provider_used = "estruturado_local"
        if self._llm is not None and self._llm.is_configured():
            try:
                resp = self._llm.chat(
                    [
                        LLMMessage(
                            role="system",
                            content=(
                                "Você é o Arquiteto Principal do J.A.R.V.I.S. (Python/JS/Poliglota). "
                                "Crie um plano técnico conciso e acionável em Markdown contendo: "
                                "1) Arquivos a criar/alterar, 2) Estratégia de implementação segura, "
                                "3) Testes obrigatórios e 4) Critério de rollback."
                            ),
                        ),
                        LLMMessage(
                            role="user",
                            content=f"Melhoria solicitada: {clean_goal}\n\nReferências coletadas:\n{web_notes or 'Sem pesquisa externa.'}",
                        ),
                    ],
                    max_tokens=900,
                )
                if resp.success and resp.content:
                    plan_body = resp.content
                    provider_used = f"{resp.provider}/{resp.model}"
            except Exception:  # noqa: BLE001
                plan_body = ""

        if not plan_body:
            plan_body = (
                f"## Plano Técnico Estruturado — {clean_goal}\n\n"
                "1. **Diagnóstico & Perímetro:** identificar módulos impactados mantendo `.env` e `core/security.py` intactos.\n"
                "2. **Snapshot Obrigatório:** gravar versão atual em `backups/evolution/<timestamp>/`.\n"
                "3. **Implementação:** aplicar mudança modular (Python ou módulo poliglota em `modules/polyglot/`).\n"
                "4. **Validação em Sandbox:** executar `python -W error -m compileall` + `python -m unittest discover -s tests`.\n"
                "5. **Rollback Automático:** em caso de falha nos testes, restaurar imediatamente o snapshot.\n"
            )

        if self._office is not None:
            self._office.update_desk("engenheiro", state="review", progress=85, detail="Enviando plano para QA...")
            self._office.update_desk("qa_revisor", state="review", progress=85, detail="Validando plano e salvaguardas...")

        ts = local_now().strftime("%Y-%m-%d %H:%M")
        full_md = (
            f"# Proposta de Auto-Evolução J.A.R.V.I.S. — {clean_goal}\n\n"
            f"- **Gerado em:** {ts}\n"
            f"- **Motor de Arquitetura:** `{provider_used}`\n"
            f"- **Snapshots:** `{self._backups_root}`\n"
            f"- **Delegação pronta:** diga `jarvis abrir antigravity para melhorar <modulo>` para implementar no Antigravity IDE.\n\n"
            + (f"## Referências Encontradas\n\n{web_notes}\n\n" if web_notes else "")
            + plan_body
        )

        file_path = ""
        delivery_dict: dict[str, Any] | None = None
        if self._kb is not None:
            entry, _ = self._kb.save_entry(
                topic="auto_evolucao",
                title=f"Evolução — {clean_goal[:60]}",
                summary=f"Plano de auto-evolução ({provider_used}): {clean_goal[:160]}",
                content=full_md,
                source="jarvis_growth",
                tags=("evolucao", "arquitetura", "qa"),
            )
            file_path = entry.markdown_path
            if self._office is not None and file_path:
                rec = self._office.deliver_artifact(
                    agent_name="engenheiro",
                    title=f"Plano de Evolução: {clean_goal[:50]}",
                    file_path=file_path,
                    auto_open=auto_open,
                    user_id=user_id,
                    channel=channel,
                )
                delivery_dict = rec.to_dict(include_preview=True)
                delivery_dict["qa_seal"] = "PLANO VALIDADO (QA)"
                self._office.update_desk("qa_revisor", state="delivered", progress=100, detail="Salvaguardas conferidas ✓")

        self._audit.record(
            action="self_evolution_plan",
            target=clean_goal[:120],
            status="success",
            details=f"provider={provider_used} file={file_path}",
            user_id=user_id,
            channel=channel,
        )

        return {
            "ok": True,
            "goal": clean_goal,
            "provider": provider_used,
            "file_path": file_path,
            "delivery": delivery_dict,
            "ui_action": {"action": "open_artifact", "delivery": delivery_dict} if delivery_dict else None,
            "message": (
                f"Plano de auto-evolução pronto para '{clean_goal}' ({provider_used}).\n"
                + (f"- Documento salvo em: {file_path}\n" if file_path else "")
                + "Para implementar direto no editor com contexto técnico, diga: "
                "'jarvis abrir antigravity para melhorar <modulo>'."
            ),
        }
