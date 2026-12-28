"""Operações modularizadas de Documentos (.md/.txt), PDF e Visão Computacional de Tela para WindowsPCController."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from core.models import ActionResult
from integrations.windows.document_generator import save_pdf_document, save_text_document
from integrations.windows.native_os import capture_screen_jpeg_bytes


def execute_create_document(
    controller: Any,
    raw_target: str,
    content: str,
    title: str = "",
    user_id: str = "local_user",
    channel: str = "terminal",
) -> ActionResult:
    """Cria um documento (.md ou .txt) dentro de diretório autorizado com auditoria."""
    decision = controller._permissions.check_path_access(raw_target, action="write")
    if not decision.allowed or decision.resolved_path is None:
        controller._audit.record(
            action="create_document",
            target=raw_target,
            status="denied",
            details=decision.reason,
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(success=False, message=decision.reason, audit_logged=True)

    target = decision.resolved_path
    if target.suffix.lower() in controller._config.blocked_file_extensions:
        reason = f"Criação bloqueada por segurança para a extensão '{target.suffix}'."
        controller._audit.record(
            action="create_document",
            target=str(target),
            status="denied",
            details=reason,
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(success=False, message=reason, audit_logged=True)

    if not target.suffix:
        target = target.with_suffix(".md")

    try:
        saved = save_text_document(target, title=title or target.stem, content=content)
        controller._audit.record(
            action="create_document",
            target=str(saved),
            status="success",
            details=f"Documento criado ({saved.stat().st_size} bytes).",
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(
            success=True,
            message=f"Documento criado com sucesso: {saved}",
            data={"path": str(saved)},
            audit_logged=True,
        )
    except OSError as exc:
        controller._audit.record(
            action="create_document",
            target=str(target),
            status="error",
            details=str(exc),
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(success=False, message=f"Falha ao criar documento: {exc}", error=str(exc))


def execute_create_pdf(
    controller: Any,
    title: str,
    content: str,
    target_directory: Path | None = None,
    directory_alias: str | None = None,
    user_id: str = "local_user",
    channel: str = "terminal",
) -> ActionResult:
    """Gera um PDF formatado em diretório autorizado ou na pasta generated_docs do HD externo."""
    dest_dir = target_directory
    if directory_alias:
        decision = controller._permissions.check_path_access(directory_alias, action="write")
        if not decision.allowed or decision.resolved_path is None:
            controller._audit.record(
                action="create_pdf",
                target=directory_alias,
                status="denied",
                details=decision.reason,
                user_id=user_id,
                channel=channel,
            )
            return ActionResult(success=False, message=decision.reason, audit_logged=True)
        dest_dir = decision.resolved_path

    if dest_dir is None:
        dest_dir = controller._permissions.allowed_directories.get("documentos") or Path.cwd()

    try:
        saved = save_pdf_document(dest_dir, title=title, content=content)
        controller._audit.record(
            action="create_pdf",
            target=str(saved),
            status="success",
            details=f"PDF gerado ({saved.stat().st_size} bytes).",
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(
            success=True,
            message=f"PDF gerado com sucesso: {saved}",
            data={"path": str(saved)},
            audit_logged=True,
        )
    except OSError as exc:
        controller._audit.record(
            action="create_pdf",
            target=title,
            status="error",
            details=str(exc),
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(success=False, message=f"Falha ao gerar PDF: {exc}", error=str(exc))


def execute_analyze_screen(
    controller: Any,
    question: str,
    llm: Any,
    user_id: str = "local_user",
    channel: str = "terminal",
) -> ActionResult:
    """Captura a tela em memória (sem gravar em disco) e analisa com visão multimodal."""
    if controller._dry_run:
        controller._audit.record(
            action="analyze_screen",
            target="screen",
            status="dry_run",
            details=question[:160],
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(
            success=True,
            message=f"[dry-run] Capturaria a tela em memória e responderia: {question or 'o que está na tela'}.",
            data={"dry_run": True},
            audit_logged=True,
        )

    if llm is None or not hasattr(llm, "analyze_image"):
        return ActionResult(
            success=False,
            message="Visão computacional indisponível: provedor multimodal não inicializado.",
        )

    img_bytes, cap_err, meta = capture_screen_jpeg_bytes(max_width=1280, quality=76)
    if cap_err or not img_bytes:
        controller._audit.record(
            action="analyze_screen",
            target="screen",
            status="error",
            details=cap_err or "Falha na captura.",
            user_id=user_id,
            channel=channel,
        )
        return ActionResult(success=False, message=cap_err or "Não foi possível capturar a tela.", audit_logged=True)

    user_q = (question or "").strip()
    vision_prompt = (
        "Você é J.A.R.V.I.S. analisando a tela atual do usuário em português do Brasil. "
        "Seja sucinto, preciso e útil (2 a 5 frases diretas). Nunca exponha senhas ou chaves de API caso apareçam na tela.\n"
        f"Pergunta do usuário: {user_q or 'Descreva o que está aberto na tela e identifique qualquer erro ou ponto importante.'}"
    )
    resp = llm.analyze_image(img_bytes, prompt=vision_prompt, mime_type="image/jpeg", max_tokens=500)
    controller._audit.record(
        action="analyze_screen",
        target="screen",
        status="success" if resp.success else "failed",
        details=f"provider={resp.provider} size={meta.get('sent_size', '?')} bytes={meta.get('bytes', 0)}",
        user_id=user_id,
        channel=channel,
    )
    if not resp.success:
        return ActionResult(
            success=False,
            message=f"Capturei sua tela ({meta.get('sent_size', '')}), mas a análise visual falhou: {resp.error}",
            data=meta,
            audit_logged=True,
        )
    return ActionResult(
        success=True,
        message=resp.content,
        data={"provider": resp.provider, "model": resp.model, **meta},
        audit_logged=True,
    )
