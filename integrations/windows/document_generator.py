"""Gerador local de documentos (.txt, .md e PDF 1.4 válido em Python puro com suporte a PT-BR)."""

from __future__ import annotations

import re
import textwrap
import unicodedata
from pathlib import Path

from core.models import local_now


def _slugify_filename(name: str, fallback: str = "documento") -> str:
    decomposed = unicodedata.normalize("NFKD", name)
    ascii_str = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", ascii_str).strip("_")
    return slug[:60] or fallback


def _pdf_escape_winansi(text: str) -> str:
    """Codifica texto em WinAnsi (cp1252) escapando caracteres especiais do formato PDF."""
    encoded = text.encode("cp1252", errors="replace").decode("latin-1")
    return encoded.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_pdf_bytes(title: str, body: str, subtitle: str = "") -> bytes:
    """Gera um arquivo PDF 1.4 estruturado, paginado e válido sem dependências externas."""
    page_width = 595   # A4 portrait (pt)
    page_height = 842
    margin_x = 54
    top_y = 785
    bottom_y = 58
    line_height = 15
    wrap_chars = 82

    header_ts = subtitle or f"Gerado por JARVIS em {local_now().strftime('%d/%m/%Y %H:%M')}"

    # Prepara linhas com metadado de estilo: (font_key, font_size, text)
    styled_lines: list[tuple[str, int, str]] = [
        ("F2", 18, title.strip() or "Documento JARVIS"),
        ("F1", 9, header_ts),
        ("F1", 10, "-" * 86),
        ("F1", 11, ""),
    ]

    for paragraph in body.splitlines():
        clean_p = paragraph.rstrip()
        if not clean_p:
            styled_lines.append(("F1", 11, ""))
            continue
        if clean_p.startswith("# "):
            for wrapped in textwrap.wrap(clean_p[2:].strip(), width=62) or [""]:
                styled_lines.append(("F2", 14, wrapped))
            continue
        if clean_p.startswith("## "):
            for wrapped in textwrap.wrap(clean_p[3:].strip(), width=72) or [""]:
                styled_lines.append(("F2", 12, wrapped))
            continue
        for wrapped in textwrap.wrap(clean_p, width=wrap_chars) or [""]:
            styled_lines.append(("F1", 11, wrapped))

    # Paginação automática
    pages: list[list[tuple[str, int, str]]] = []
    current_page: list[tuple[str, int, str]] = []
    y = top_y
    for item in styled_lines:
        step = 24 if item[1] >= 16 else (18 if item[1] >= 12 else line_height)
        if y - step < bottom_y and current_page:
            pages.append(current_page)
            current_page = []
            y = top_y
        current_page.append(item)
        y -= step
    if current_page or not pages:
        pages.append(current_page)

    # Montagem de objetos PDF 1.4
    # Obj 1: Catalog, Obj 2: Pages, Obj 3: Helvetica (WinAnsiEncoding), Obj 4: Helvetica-Bold
    objects: list[bytes] = []
    page_obj_ids: list[int] = []

    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(b"")  # Placeholder para /Pages (preenchido após criar páginas)
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")

    total_pages = len(pages)
    for page_idx, page_lines in enumerate(pages, start=1):
        stream_cmds: list[str] = []
        y = top_y
        for font_key, font_size, line_text in page_lines:
            step = 24 if font_size >= 16 else (18 if font_size >= 12 else line_height)
            if line_text:
                escaped = _pdf_escape_winansi(line_text)
                stream_cmds.append(
                    f"BT /{font_key} {font_size} Tf {margin_x} {y} Td ({escaped}) Tj ET"
                )
            y -= step

        footer = _pdf_escape_winansi(f"JARVIS Personal Assistant  |  Pagina {page_idx}/{total_pages}")
        stream_cmds.append(f"BT /F1 8 Tf {margin_x} 30 Td ({footer}) Tj ET")

        stream_data = ("\n".join(stream_cmds) + "\n").encode("latin-1", errors="replace")
        content_obj_id = len(objects) + 1
        objects.append(
            f"<< /Length {len(stream_data)} >>\nstream\n".encode("ascii")
            + stream_data
            + b"endstream"
        )

        page_obj_id = len(objects) + 1
        page_obj_ids.append(page_obj_id)
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R "
                f"/MediaBox [0 0 {page_width} {page_height}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
                f"/Contents {content_obj_id} 0 R >>"
            ).encode("ascii")
        )

    kids_ref = " ".join(f"{pid} 0 R" for pid in page_obj_ids)
    objects[1] = f"<< /Type /Pages /Kids [{kids_ref}] /Count {len(page_obj_ids)} >>".encode("ascii")

    # Serialização com tabela xref exata
    chunks: list[bytes] = [b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"]
    offsets: list[int] = [0]
    current_offset = len(chunks[0])

    for obj_num, obj_body in enumerate(objects, start=1):
        offsets.append(current_offset)
        entry = f"{obj_num} 0 obj\n".encode("ascii") + obj_body + b"\nendobj\n"
        chunks.append(entry)
        current_offset += len(entry)

    xref_offset = current_offset
    xref_lines = [f"xref\n0 {len(objects) + 1}\n", "0000000000 65535 f \n"]
    for off in offsets[1:]:
        xref_lines.append(f"{off:010d} 00000 n \n")
    chunks.append("".join(xref_lines).encode("ascii"))

    trailer = (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    ).encode("ascii")
    chunks.append(trailer)
    return b"".join(chunks)


def save_pdf_document(directory: Path, title: str, content: str, subtitle: str = "") -> Path:
    """Salva um arquivo PDF datado no diretório alvo evitando sobrescritas."""
    directory.mkdir(parents=True, exist_ok=True)
    date_prefix = local_now().strftime("%Y-%m-%d")
    slug = _slugify_filename(title, fallback="relatorio_jarvis")
    target = directory / f"{date_prefix}_{slug}.pdf"
    counter = 2
    while target.exists():
        target = directory / f"{date_prefix}_{slug}_{counter}.pdf"
        counter += 1
    target.write_bytes(build_pdf_bytes(title=title, body=content, subtitle=subtitle))
    return target


def save_text_document(target_path: Path, title: str, content: str) -> Path:
    """Salva um documento Markdown ou TXT formatado."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if target_path.suffix.lower() == ".md":
        body = (
            f"# {title.strip() or target_path.stem}\n\n"
            f"_Gerado por JARVIS em {local_now().strftime('%d/%m/%Y %H:%M')}_\n\n"
            f"{content.strip()}\n"
        )
    else:
        body = f"{title.strip()}\n{'=' * len(title.strip())}\n\n{content.strip()}\n" if title.strip() else content
    target_path.write_text(body, encoding="utf-8")
    return target_path
