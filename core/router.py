"""Roteador de intenções, normalização PT-BR e detecção de palavra de ativação."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from core.models import ChannelType, SkillProtocol, UserRequest

_WAKE_PREFIX_TEMPLATE = r"^(?:(?:ei|ey|oi|ola|ol[aá]|ok|hey|fala)[,!]?\s+)?{wake}(?:[\s,.:;!?-]+|$)"


def normalize_text(text: str) -> str:
    """Remove acentos, espaços duplicados, pontuação final (.?!,;) e converte para minúsculas."""
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    collapsed = re.sub(r"\s+", " ", ascii_only).strip().lower()
    return re.sub(r"[.?!,;]+$", "", collapsed).strip()


def extract_original_tail(raw_text: str, normalized_tail: str, strip_quotes: bool = False) -> str:
    """Recupera a cauda preservando caixa/acentos/caminhos reais e removendo pontuação final (.?!,;)."""
    clean_norm_tail = re.sub(r"[.?!,;]+$", "", normalized_tail.strip()).strip()
    clean_raw = re.sub(r"[.?!,;]+$", "", raw_text.strip()).strip()
    tail_words = clean_norm_tail.split()
    raw_words = clean_raw.split()
    if not tail_words or len(tail_words) > len(raw_words):
        result = clean_norm_tail
    else:
        result = " ".join(raw_words[-len(tail_words) :]).strip()
        result = re.sub(r"[.?!,;]+$", "", result).strip()
    if strip_quotes:
        result = result.strip('"').strip("'")
    return result


def parse_user_request(
    raw_text: str,
    wake_word: str = "jarvis",
    channel: ChannelType = ChannelType.TERMINAL,
    user_id: str = "local_user",
) -> UserRequest:
    """Constrói um UserRequest identificando e removendo a palavra de ativação."""
    stripped = raw_text.strip()
    wake_norm = normalize_text(wake_word) or "jarvis"

    # Match no texto original normalizando acento apenas na comparação de prefixo
    norm_full = normalize_text(stripped)
    pattern = re.compile(_WAKE_PREFIX_TEMPLATE.format(wake=re.escape(wake_norm)), re.IGNORECASE)
    match = pattern.match(norm_full)

    wake_detected = False
    cleaned = stripped

    if match:
        wake_detected = True
        # Também remove prefixo equivalente preservando maiúsculas/acentos do restante em raw_text
        raw_pattern = re.compile(
            r"^(?:(?:ei|ey|oi|ol[aá]|ok|hey|fala)[,!]?\s+)?"
            + re.escape(wake_word)
            + r"(?:[\s,.:;!?-]+|$)",
            re.IGNORECASE,
        )
        cleaned = raw_pattern.sub("", stripped, count=1).strip()
        if cleaned == stripped:
            # Caso raro de acentuação diferente no prefixo
            cleaned = norm_full[match.end() :].strip()
    else:
        # Detecta vocativo final explícito (ex.: "abre o notepad, jarvis"), sem mutilar frases como "quem criou o jarvis?"
        tail_pattern = re.compile(
            rf"(?:[,;:-]\s*|\s+){re.escape(wake_word)}[\s?!.]*$",
            re.IGNORECASE,
        )
        m_tail = tail_pattern.search(stripped)
        if m_tail:
            prefix_before = stripped[: m_tail.start()].strip()
            norm_prefix_tokens = normalize_text(prefix_before).split() if prefix_before else []
            last_word = norm_prefix_tokens[-1] if norm_prefix_tokens else ""
            has_punct_sep = any(ch in m_tail.group(0)[:3] for ch in ",;:-")
            if has_punct_sep or last_word not in {"o", "a", "do", "da", "de", "no", "na", "sobre", "pelo", "pela", "com", "para", "meu", "seu", "ei", "oi", "ola", "hey"}:
                wake_detected = True
                cleaned = prefix_before

    normalized_cleaned = normalize_text(cleaned)
    return UserRequest(
        raw_text=stripped,
        cleaned_text=cleaned,
        normalized_text=normalized_cleaned,
        wake_word_detected=wake_detected,
        channel=channel,
        user_id=user_id,
    )


@dataclass(frozen=True)
class RouteMatch:
    """Skill selecionada pelo roteador e respectiva pontuação."""

    skill: SkillProtocol
    score: float


class IntentRouter:
    """Seleciona a skill mais adequada para uma requisição com base em score e prioridade."""

    def __init__(self, skills: list[SkillProtocol] | None = None) -> None:
        self._skills: list[SkillProtocol] = []
        if skills:
            for skill in skills:
                self.register(skill)

    def register(self, skill: SkillProtocol) -> None:
        """Registra uma skill substituindo eventual duplicata pelo mesmo nome."""
        self._skills = [s for s in self._skills if s.name != skill.name]
        self._skills.append(skill)
        self._skills.sort(key=lambda s: s.priority)

    @property
    def skills(self) -> tuple[SkillProtocol, ...]:
        return tuple(self._skills)

    def route(self, request: UserRequest) -> RouteMatch | None:
        """Avalia todas as skills registradas e retorna a de maior confiança."""
        best_skill: SkillProtocol | None = None
        best_score = 0.0

        for skill in self._skills:
            try:
                score = float(skill.match_score(request))
            except Exception:  # noqa: BLE001 — skill malformada não derruba roteamento
                continue

            if score <= 0.0:
                continue

            if best_skill is None or score > best_score or (
                score == best_score and skill.priority < best_skill.priority
            ):
                best_skill = skill
                best_score = score

        if best_skill is None:
            return None
        return RouteMatch(skill=best_skill, score=best_score)
