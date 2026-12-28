"""Skill de Sabedoria Bíblica, Mentor Espiritual e Mentor do Dia a Dia do JARVIS."""

from __future__ import annotations

import re
from typing import Any

from core.llm import LLMMessage
from core.models import ActionResult, UserRequest
from sensors.bible import BibleWisdomService
from skills.base import BaseSkill

_DEVOTIONAL_TRIGGERS = {
    "devocional",
    "devocional do dia",
    "versiculo do dia",
    "palavra do dia",
    "reflexao do dia",
    "mensagem espiritual",
    "mentoria espiritual",
    "mentoria do dia",
    "conselho do dia",
    "conselho espiritual",
}
_PROVERB_DAY_TRIGGERS = {
    "proverbio do dia",
    "proverbios do dia",
    "sabedoria do dia",
}
_PLAN_TRIGGERS = {
    "plano de leitura biblica",
    "planos de leitura biblica",
    "plano biblico",
    "planos biblicos",
    "plano de leitura da biblia",
    "como ler a biblia",
}
_THEMES_LIST_TRIGGERS = {
    "temas biblicos",
    "temas da biblia",
    "temas de mentoria",
}

_NON_BIBLE_READ_FIRST_WORDS = {"arquivo", "documento", "pasta", "pagina", "pdf", "nota", "texto", "email", "log", "planilha"}
_READ_PASSAGE_RE = re.compile(
    r"^(?:ler\s+(?:a\s+)?biblia|biblia|versiculo|passagem|leia|ler)\s+([1-3]?\s*[a-z.]+(?:\s+[a-z]+){0,2}\s+\d+(?:[:,]\d+(?:-\d+)?)?(?:\s+(?:nvi|ara|acf|ntlh|kjv|almeida))?)$"
)
_COMPARE_VERSIONS_RE = re.compile(r"^comparar\s+(?:versoes|traducoes)\s+(.+)$")
_SET_VERSION_RE = re.compile(r"^(?:versao|traducao)\s+(?:da\s+)?biblia\s+([a-z]+)$")
_THEOLOGY_STUDY_RE = re.compile(
    r"^(?:estudo\s+teologico|teologia(?:\s+sobre)?|contexto\s+biblico(?:\s+de)?|estudar\s+sobre)\s+(.+)$"
)
_CROSS_REF_RE = re.compile(r"^(?:referencias\s+cruzadas|passagens\s+relacionadas)\s+(.+)$")
_BIBLE_THEME_RE = re.compile(
    r"^(?:o\s+que\s+a\s+biblia\s+diz\s+sobre|versiculos?\s+(?:sobre|para)|palavra\s+biblica\s+sobre|conselho\s+biblico\s+(?:sobre|para)|mentoria\s+(?:espiritual|biblica)(?:\s+(?:sobre|para))?)\s+(.+)$"
)
_PRAYER_RE = re.compile(
    r"^(?:fazer\s+uma\s+oracao|oracao|ore\s+comigo|orar)(?:\s+(?:por|sobre|para)\s+(.+))?$"
)
_SAVE_STUDY_RE = re.compile(
    r"^salvar\s+estudo\s+biblico\s+(.+)$"
)


class SpiritualAndDailyMentorSkill(BaseSkill):
    name = "spiritual_mentor"
    description = "Mentor espiritual bíblico e mentor prático do dia a dia (Bíblia Almeida, devocional, oração e conselhos)."
    priority = 29
    examples = (
        "devocional do dia",
        "versiculo do dia",
        "proverbio do dia",
        "ler biblia Salmos 23",
        "versiculo João 3:16",
        "o que a biblia diz sobre ansiedade",
        "oracao por sabedoria",
        "mentoria do dia",
    )

    def match_score(self, request: UserRequest) -> float:
        text = request.normalized_text
        if not text:
            return 0.0
        if (
            text in _DEVOTIONAL_TRIGGERS
            or text in _PROVERB_DAY_TRIGGERS
            or text in _PLAN_TRIGGERS
            or text in _THEMES_LIST_TRIGGERS
            or text in {"versoes biblia", "traducoes biblia", "temas teologia"}
        ):
            return 0.97
        if (
            _COMPARE_VERSIONS_RE.match(text)
            or _SET_VERSION_RE.match(text)
            or _CROSS_REF_RE.match(text)
            or _BIBLE_THEME_RE.match(text)
            or _SAVE_STUDY_RE.match(text)
        ):
            return 0.965
        if m_th := _THEOLOGY_STUDY_RE.match(text):
            if text.startswith(("estudo teologico", "teologia", "contexto biblico")):
                return 0.965
            # "estudar sobre ..." só captura se for explicitamente tema teológico conhecido
            if any(k in m_th.group(1) for k in ("biblia", "jesus", "criacao", "espirito santo", "graca", "salvacao")):
                return 0.96
        if m_read := _READ_PASSAGE_RE.match(text):
            first_token = m_read.group(1).strip().split()[0].rstrip(".")
            if first_token in _NON_BIBLE_READ_FIRST_WORDS:
                return 0.0
            return 0.96
        if _PRAYER_RE.match(text):
            return 0.95
        return 0.0

    @staticmethod
    def _get_bible(context: Any) -> BibleWisdomService:
        service = context.sensors.get("bible")
        if service is None:
            service = BibleWisdomService(http_client=context.sensors.get("http"))
            context.sensors["bible"] = service
        return service

    def execute(self, request: UserRequest, context: Any) -> ActionResult:
        norm = request.normalized_text
        raw = request.cleaned_text
        title = context.config.assistant.user_title
        bible = self._get_bible(context)

        # 1) Planos de leitura / temas disponíveis
        if norm in _PLAN_TRIGGERS:
            return ActionResult(success=True, message=bible.get_reading_plans())

        if norm in _THEMES_LIST_TRIGGERS:
            themes = ", ".join(bible.list_themes())
            return ActionResult(
                success=True,
                message=f"Temas de mentoria bíblica imediata, {title}: {themes}. Pergunte sobre qualquer assunto ou passagem.",
            )

        if norm in {"versoes biblia", "traducoes biblia"}:
            vers = ", ".join(f"{v['code']} ({v['name']})" for v in bible.list_translations())
            return ActionResult(
                success=True,
                message=f"Traduções disponíveis (padrão atual: {bible.default_translation.upper()}): {vers}.",
                data={"default": bible.default_translation, "translations": bible.list_translations()},
            )

        if norm == "temas teologia":
            return ActionResult(
                success=True,
                message=f"Estudos teológicos prontos, {title}: {', '.join(bible.list_theology_topics())} (ou qualquer dos 66 livros via 'contexto biblico <livro>').",
            )

        if match := _SET_VERSION_RE.match(norm):
            ok, msg = bible.set_default_translation(match.group(1))
            return ActionResult(success=ok, message=msg, data={"default_translation": bible.default_translation})

        if match := _COMPARE_VERSIONS_RE.match(norm):
            raw_ref = re.sub(r"^comparar\s+(?:vers[oõ]es|tradu[cç][oõ]es)\s+", "", raw.strip(), flags=re.IGNORECASE).strip()
            comp = bible.compare_translations(raw_ref or match.group(1))
            if not comp["comparisons"]:
                return ActionResult(success=False, message=f"Não encontrei '{raw_ref}' para comparação.")
            lines = [f"Comparação de Traduções — {comp['reference']}:"]
            for item in comp["comparisons"]:
                lines.append(f'• [{item["version"]}] "{item["text"]}"')
            if comp["cross_references"]:
                xrefs = "; ".join(f"{x['reference']}" for x in comp["cross_references"][:3])
                lines.append(f"Referências cruzadas: {xrefs}.")
            return ActionResult(success=True, message="\n".join(lines), data=comp)

        if match := _CROSS_REF_RE.match(norm):
            raw_ref = re.sub(r"^(?:refer[eê]ncias\s+cruzadas|passagens\s+relacionadas)\s+", "", raw.strip(), flags=re.IGNORECASE).strip()
            xrefs = bible.get_cross_references(raw_ref or match.group(1))
            lines = [f"Referências Cruzadas para {raw_ref or match.group(1)}:"]
            for x in xrefs:
                lines.append(f"• {x['reference']}: {x['note']}")
            return ActionResult(success=True, message="\n".join(lines), data={"cross_references": xrefs})

        if match := _THEOLOGY_STUDY_RE.match(norm):
            study = bible.get_theology_study(match.group(1))
            if study is not None:
                lines = [f"Estudo Teológico — {study['title']}:", study["overview"]]
                for sec_title, sec_body in study.get("sections", []):
                    lines.append(f"• {sec_title}: {sec_body}")
                if study.get("key_refs"):
                    lines.append("Passagens-chave: " + ", ".join(study["key_refs"]) + ".")
                return ActionResult(success=True, message="\n".join(lines), data=study)

        # 2) Provérbio do dia (capítulo conforme o dia do mês)
        if norm in _PROVERB_DAY_TRIGGERS:
            ch, passage = bible.get_proverb_of_the_day()
            if passage.available:
                msg = (
                    f"Provérbio do dia (dia {ch} — {passage.reference}):\n"
                    f'"{passage.text[:520]}"\n'
                    f"Aplicação prática, {title}: leve um versículo desse capítulo como régua das suas palavras e decisões hoje."
                )
            else:
                dev = bible.get_daily_devotional()
                msg = f"Provérbio do dia (cap. {ch} offline). Sabedoria para hoje ({dev.reference}): \"{dev.verse_text}\" — {dev.reflection}"
            return ActionResult(success=True, message=msg, data={"chapter": ch, "reference": passage.reference})

        # 3) Devocional / Versículo / Mentoria do dia
        if norm in _DEVOTIONAL_TRIGGERS:
            dev = bible.get_daily_devotional()
            routine_hint = ""
            try:
                routine = context.memory.list_routine()
                if routine:
                    first = routine[0]
                    routine_hint = f"\nFoco da rotina: {first.time_label} — {first.title}."
            except Exception:  # noqa: BLE001
                pass
            msg = (
                f"Devocional & Mentoria de Hoje ({dev.theme}), {title}:\n"
                f'• {dev.reference}: "{dev.verse_text}"\n'
                f"• Reflexão: {dev.reflection}\n"
                f"• Passo prático: {dev.daily_action}{routine_hint}"
            )
            return ActionResult(
                success=True,
                message=msg,
                data={
                    "theme": dev.theme,
                    "reference": dev.reference,
                    "prayer": dev.short_prayer,
                },
            )

        # 4) Leitura de passagem bíblica específica (preserva acentos como 'Jó' usando raw)
        if match := _READ_PASSAGE_RE.match(norm):
            raw_ref = re.sub(
                r"^(?:ler\s+(?:a\s+)?b[ií]blia|b[ií]blia|vers[ií]culo|passagem|leia|ler)\s+",
                "",
                raw.strip(),
                flags=re.IGNORECASE,
            ).strip()
            ref_str = raw_ref if raw_ref else match.group(1).strip()
            passage = bible.lookup_passage(ref_str)
            if not passage.available:
                return ActionResult(success=False, message=passage.error or f"Passagem '{ref_str}' não encontrada.")
            msg = f"{passage.reference} ({passage.translation}):\n\"{passage.text}\""
            if passage.book_info:
                msg += f"\nContexto: {passage.book_info}"
            xrefs = bible.get_cross_references(passage.reference)
            if xrefs:
                msg += "\nReferências cruzadas: " + ", ".join(x["reference"] for x in xrefs[:3]) + "."
            return ActionResult(
                success=True,
                message=msg,
                data={
                    "reference": passage.reference,
                    "translation": passage.translation,
                    "book_info": passage.book_info,
                    "cross_references": xrefs,
                },
            )

        # 5) Salvar estudo bíblico no Segundo Cérebro (D:\JARVIS_KB\study_notes\biblia\)
        if match := _SAVE_STUDY_RE.match(norm):
            topic_or_ref = (
                re.sub(r"[.?!,;]+$", "", raw.split(None, 3)[-1]).strip()
                if len(raw.split()) >= 4
                else match.group(1).strip()
            )
            passage = bible.lookup_passage(topic_or_ref)
            theme_data = bible.search_by_theme(topic_or_ref) if not passage.available else None
            if passage.available:
                title_note = f"Estudo Bíblico — {passage.reference}"
                summary = passage.text[:240]
                body = f"## Texto ({passage.translation})\n\n{passage.text}\n\n## Contexto\n\n{passage.book_info}\n"
            elif theme_data is not None:
                title_note = f"Estudo Bíblico — {theme_data['title']}"
                summary = theme_data["reflection"]
                verses_md = "\n".join(f"- **{r}**: {t}" for r, t in theme_data["verses"])
                body = (
                    f"## Versículos-Chave\n\n{verses_md}\n\n"
                    f"## Reflexão\n\n{theme_data['reflection']}\n\n"
                    f"## Ação Prática\n\n{theme_data['action']}\n\n"
                    f"## Oração\n\n{theme_data['prayer']}\n"
                )
            else:
                return ActionResult(
                    success=False,
                    message=f"Informe uma referência (ex.: 'salvar estudo biblico Salmos 23') ou tema (ex.: 'salvar estudo biblico sabedoria'), {title}.",
                )
            entry, status = context.knowledge_base.save_entry(
                topic="biblia",
                title=title_note,
                summary=summary,
                content=body,
                source="jarvis_mentor_biblico",
                tags=("biblia", "devocional", "mentoria"),
            )
            return ActionResult(
                success=True,
                message=f"Estudo '{title_note}' salvo no Segundo Cérebro ({entry.markdown_path}).",
                data={"entry_id": entry.id, "path": entry.markdown_path, "external": status.using_external_drive},
            )

        # 6) Oração breve e respeitosa
        if match := _PRAYER_RE.match(norm):
            motive = (match.group(1) or "").strip()
            theme_hit = bible.search_by_theme(motive) if motive else None
            if theme_hit:
                return ActionResult(
                    success=True,
                    message=f"Oração ({theme_hit['title']}), {title}:\n{theme_hit['prayer']}",
                )
            if motive and context.llm is not None and context.llm.is_configured():
                resp = context.llm.chat(
                    [
                        LLMMessage(
                            role="system",
                            content=(
                                f"Você é JARVIS, mentor espiritual cristão sábio, humilde e fiel às Escrituras. "
                                f"Escreva uma oração breve (3 a 4 frases), sincera e serena em português do Brasil para '{title}'."
                            ),
                        ),
                        LLMMessage(role="user", content=f"Escreva uma oração por: {motive}"),
                    ],
                    max_tokens=220,
                )
                if resp.success and resp.content:
                    return ActionResult(success=True, message=resp.content)
            dev = bible.get_daily_devotional()
            return ActionResult(success=True, message=f"Oração para hoje, {title}:\n{dev.short_prayer}")

        # 7) "O que a Bíblia diz sobre <tema>" / Mentoria temática
        if match := _BIBLE_THEME_RE.match(norm):
            theme_q = match.group(1).strip()
            hit = bible.search_by_theme(theme_q)
            if hit is not None:
                v_lines = "\n".join(f'• {ref}: "{txt}"' for ref, txt in hit["verses"][:2])
                msg = (
                    f"{hit['title']}, {title}:\n"
                    f"{v_lines}\n"
                    f"Conselho prático: {hit['reflection']} {hit['action']}"
                )
                return ActionResult(success=True, message=msg, data={"theme": hit["theme"]})

            # Se tema não está no acervo curado, usa o LLM como mentor bíblico sábio e sucinto
            if context.llm is not None and context.llm.is_configured():
                resp = context.llm.chat(
                    [
                        LLMMessage(
                            role="system",
                            content=(
                                f"Você é JARVIS, mentor espiritual profundo conhecedor da Bíblia Sagrada e mentor prático do dia a dia. "
                                f"Trate o usuário como '{title}'. Responda em 3 a 5 frases curtas: cite 1 ou 2 referências bíblicas reais "
                                "e entregue uma aplicação prática clara para o cotidiano."
                            ),
                        ),
                        LLMMessage(role="user", content=f"O que a Bíblia ensina sobre: {theme_q}"),
                    ],
                    max_tokens=360,
                )
                if resp.success and resp.content:
                    return ActionResult(success=True, message=resp.content)

            return ActionResult(
                success=True,
                message=(
                    f"Ainda não tenho '{theme_q}' no acervo offline, {title}. "
                    f"Temas offline prontos: {', '.join(bible.list_themes())}."
                ),
            )

        return ActionResult(success=False, message="Comando de mentoria bíblica não reconhecido.")
