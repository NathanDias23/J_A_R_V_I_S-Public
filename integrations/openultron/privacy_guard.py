# SPDX-License-Identifier: Apache-2.0
# Derived/adapted from OpenUltron (https://github.com/codeWithNitish01/OpenUltron), Apache License 2.0.
# Modified for J.A.R.V.I.S. (2026): added Cerebras key, CPF and labelled phone detectors and universal cloud/log/trace wiring.
"""Escudo de Privacidade OWASP LLM02 derivado do OpenUltron (redação de PII/OTP/cartões/chaves).

Complementa `core/security.py` removendo dados sensíveis antes de chamadas de nuvem, logs ou
envios externos, além de bloquear automações Pilot em janelas bancárias/de senhas.
"""

from __future__ import annotations

import re
from typing import Iterable

REDACTED_TAG = "[OCULTO_ULTRON]"

_TOKEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S)),
    ("nvidia_key", re.compile(r"\bnvapi-[A-Za-z0-9_-]{16,}\b")),
    ("cerebras_key", re.compile(r"\bcsk-[A-Za-z0-9_-]{16,}\b")),
    ("github_pat", re.compile(r"\b(?:ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{16,}\b")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google_key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}\b")),
    ("telegram_bot", re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{24,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    ("api_prefix", re.compile(r"\b(?:sk|rk|pk|gsk)[_-][A-Za-z0-9_-]{16,}\b")),
)

_OTP_RE = re.compile(
    r"(?i)\b(otp|one[- ]time|c[oó]digo\s+de\s+verifica[cç][aã]o|verification\s+code|"
    r"c[oó]digo\s+de\s+seguran[cç]a|security\s+code|2fa|token\s+sms)\b"
    r"([^.\n\d]{0,36}?)\b(\d{4,8})\b"
)

_LABELLED_SECRET_RE = re.compile(
    r"(?i)\b(senha|password|passcode|passwd|pwd|pin|cvv|cvc|secret|api[ _-]?key|access[ _-]?token)\b"
    r"(\s*(?:e|é|is|:|=|-)\s*)([^\s&'\",;}{]{3,})"
)

_AUTH_HEADER_RE = re.compile(r"(?im)^([ \t]*(?:authorization|(?:set-)?cookie)[ \t]*:[ \t]*)(.+)$")
_CARD_CANDIDATE_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_CPF_FORMATTED_RE = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")
_CPF_LABELLED_RE = re.compile(r"(?i)\b(cpf)\b(\s*(?:e|é|is|:|=|-)\s*)(\d{11})\b")
_PHONE_LABELLED_RE = re.compile(
    r"(?i)\b(telefone|celular|whatsapp|fone|phone)\b(\s*(?:e|é|is|:|=|-)\s*)(\+?\d[\d\s().-]{7,16}\d)"
)

# Aplicativos / títulos bloqueados por padrão no modo Pilot (bancos, cofres de senha e elevação OS)
_SENSITIVE_WINDOW_KEYWORDS: tuple[str, ...] = (
    "1password",
    "bitwarden",
    "keepass",
    "lastpass",
    "dashlane",
    "proton pass",
    "credential manager",
    "gerenciador de credenciais",
    "nubank",
    "itau",
    "itaú",
    "bradesco",
    "santander",
    "banco do brasil",
    "caixa economica",
    "caixa econômica",
    "mercado pago",
    "paypal",
    "stripe",
    "binance",
    "coinbase",
    "metamask",
    "phantom wallet",
    "regedit",
    "editor do registro",
    "controle de conta de usuário",
    "user account control",
    "password",
    "senha",
)


def _passes_luhn(digits: str) -> bool:
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    alt = False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def scrub_sensitive_data(
    text: str,
    *,
    extra_secrets: Iterable[str] = (),
) -> tuple[str, list[str]]:
    """Remove PII/OTP/cartões (Luhn)/tokens antes de qualquer saída externa ou chamada de nuvem."""
    if not text:
        return "", []

    cleaned = str(text)
    findings: list[str] = []

    for secret in extra_secrets:
        s = (secret or "").strip()
        if len(s) >= 8 and s in cleaned:
            cleaned = cleaned.replace(s, REDACTED_TAG)
            if "env_secret" not in findings:
                findings.append("env_secret")

    for label, pat in _TOKEN_PATTERNS:
        if pat.search(cleaned):
            cleaned = pat.sub(REDACTED_TAG, cleaned)
            findings.append(label)

    if _AUTH_HEADER_RE.search(cleaned):
        cleaned = _AUTH_HEADER_RE.sub(rf"\1{REDACTED_TAG}", cleaned)
        findings.append("auth_or_cookie_header")

    if _OTP_RE.search(cleaned):
        cleaned = _OTP_RE.sub(rf"\1\2{REDACTED_TAG}", cleaned)
        findings.append("otp_code")

    if _LABELLED_SECRET_RE.search(cleaned):
        cleaned = _LABELLED_SECRET_RE.sub(rf"\1\2{REDACTED_TAG}", cleaned)
        findings.append("labelled_secret")

    if _CPF_FORMATTED_RE.search(cleaned):
        cleaned = _CPF_FORMATTED_RE.sub(REDACTED_TAG, cleaned)
        findings.append("cpf")

    if _CPF_LABELLED_RE.search(cleaned):
        cleaned = _CPF_LABELLED_RE.sub(rf"\1\2{REDACTED_TAG}", cleaned)
        if "cpf" not in findings:
            findings.append("cpf")

    if _PHONE_LABELLED_RE.search(cleaned):
        cleaned = _PHONE_LABELLED_RE.sub(rf"\1\2{REDACTED_TAG}", cleaned)
        findings.append("phone_number")

    def _replace_card(match: re.Match[str]) -> str:
        raw = match.group(0)
        digits = re.sub(r"\D", "", raw)
        if _passes_luhn(digits):
            if "credit_card_luhn" not in findings:
                findings.append("credit_card_luhn")
            return REDACTED_TAG
        return raw

    cleaned = _CARD_CANDIDATE_RE.sub(_replace_card, cleaned)
    return cleaned, findings


def is_sensitive_window(window_title: str, process_name: str = "") -> bool:
    """Retorna True se a janela/processo pertencer a banco, cofre de senhas ou controle privilegiado."""
    hay = f"{window_title or ''} {process_name or ''}".lower()
    return any(kw in hay for kw in _SENSITIVE_WINDOW_KEYWORDS)
