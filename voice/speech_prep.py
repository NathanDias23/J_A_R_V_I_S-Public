"""Pré-processador de texto para fala (TTS): normalização bíblica, ritmo natural e limpeza técnica."""

from __future__ import annotations

import re
import unicodedata

from core.llm_types import strip_model_reasoning

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s,;)\"']+")
_UNIX_PATH_RE = re.compile(r"(?:^|\s)/(?:[\w.-]+/)+[\w.-]+")
_WIKILINK_RE = re.compile(r"\[\[(?:[^|\]]+\|)?([^\]]+)\]\]")
_MARKDOWN_DECOR_RE = re.compile(r"[*_`~#>]+")
_BULLET_LINE_RE = re.compile(r"(?m)^\s*[-•*]\s+")
_ENV_VAR_RE = re.compile(r"\b([A-Z]{2,}(?:_[A-Z0-9]+)+)\b")
_SPACED_DASH_RE = re.compile(r"\s+[-—–]\s+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_MULTI_COMMA_RE = re.compile(r"(?:,\s*){2,}")

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://|mailto:)[^)]+\)", re.IGNORECASE)
_THOUSANDS_BRL_RE = re.compile(r"\bR\$\s*(\d{1,3}(?:\.\d{3})+)(?:,(\d{2}))?\b")

# Abreviações de 2 letras que também são palavras comuns em português:
# só convertem se estiverem capitalizadas (ex.: "Is 41:10", "At 2:38") ou com ponto (ex.: "is. 41:10").
_CASE_SENSITIVE_SHORT_ABBREVS: frozenset[str] = frozenset({"am", "at", "ex", "is", "na", "os"})

# Todos os 66 livros da Bíblia Sagrada (Antigo e Novo Testamento):
# (nome_falado_pt, aliases_sem_acento_em_minusculas)
_BIBLE_BOOKS_SPEECH: tuple[tuple[str, tuple[str, ...]], ...] = (
    # Antigo Testamento (39 livros)
    ("Gênesis", ("genesis", "gn", "gen")),
    ("Êxodo", ("exodo", "ex", "exo")),
    ("Levítico", ("levitico", "lv", "lev")),
    ("Números", ("numeros", "nm", "num")),
    ("Deuteronômio", ("deuteronomio", "dt", "deut")),
    ("Josué", ("josue", "js", "jos")),
    ("Juízes", ("juizes", "jz", "jui")),
    ("Rute", ("rute", "rt", "rut")),
    ("1 Samuel", ("1 samuel", "1samuel", "1 sm", "1sm", "1 sam", "1sam", "1º samuel", "1o samuel")),
    ("2 Samuel", ("2 samuel", "2samuel", "2 sm", "2sm", "2 sam", "2sam", "2º samuel", "2o samuel")),
    ("1 Reis", ("1 reis", "1reis", "1 rs", "1rs", "1 re", "1re", "1º reis", "1o reis")),
    ("2 Reis", ("2 reis", "2reis", "2 rs", "2rs", "2 re", "2re", "2º reis", "2o reis")),
    ("1 Crônicas", ("1 cronicas", "1cronicas", "1 cr", "1cr", "1 cro", "1cro", "1º cronicas", "1o cronicas")),
    ("2 Crônicas", ("2 cronicas", "2cronicas", "2 cr", "2cr", "2 cro", "2cro", "2º cronicas", "2o cronicas")),
    ("Esdras", ("esdras", "ed", "esd")),
    ("Neemias", ("neemias", "ne", "nee")),
    ("Ester", ("ester", "et", "est")),
    ("Jó", ("job",)),
    ("Salmos", ("salmos", "salmo", "sl", "sal", "ps", "psalm", "psalms")),
    ("Provérbios", ("proverbios", "proverbio", "pv", "prov", "pr")),
    ("Eclesiastes", ("eclesiastes", "ec", "ecl")),
    ("Cantares", ("cantares", "canticos", "cantico dos canticos", "cantares de salomao", "ct", "cant")),
    ("Isaías", ("isaias", "is", "isa")),
    ("Jeremias", ("jeremias", "jr", "jer")),
    ("Lamentações", ("lamentacoes", "lamentacoes de jeremias", "lm", "lam")),
    ("Ezequiel", ("ezequiel", "ez", "eze")),
    ("Daniel", ("daniel", "dn", "dan")),
    ("Oseias", ("oseias", "os", "ose")),
    ("Joel", ("joel", "jl")),
    ("Amós", ("amos", "am")),
    ("Obadias", ("obadias", "ob", "oba")),
    ("Jonas", ("jonas", "jn", "jon")),
    ("Miqueias", ("miqueias", "mq", "miq")),
    ("Naum", ("naum", "na", "nau")),
    ("Habacuque", ("habacuque", "hc", "hab")),
    ("Sofonias", ("sofonias", "sf", "sof")),
    ("Ageu", ("ageu", "ag")),
    ("Zacarias", ("zacarias", "zc", "zac")),
    ("Malaquias", ("malaquias", "ml", "mal")),
    # Novo Testamento (27 livros)
    ("Mateus", ("mateus", "mt", "mat")),
    ("Marcos", ("marcos", "mc", "mar", "mr")),
    ("Lucas", ("lucas", "lc", "luc")),
    ("João", ("joao", "jo", "joa", "jn")),
    ("Atos", ("atos dos apostolos", "atos", "at")),
    ("Romanos", ("romanos", "rm", "rom")),
    ("1 Coríntios", ("1 corintios", "1corintios", "1 co", "1co", "1 cor", "1cor", "1ª corintios", "1a corintios")),
    ("2 Coríntios", ("2 corintios", "2corintios", "2 co", "2co", "2 cor", "2cor", "2ª corintios", "2a corintios")),
    ("Gálatas", ("galatas", "gl", "gal")),
    ("Efésios", ("efesios", "ef", "efe")),
    ("Filipenses", ("filipenses", "fp", "fil", "fl")),
    ("Colossenses", ("colossenses", "cl", "col")),
    (
        "1 Tessalonicenses",
        ("1 tessalonicenses", "1tessalonicenses", "1 ts", "1ts", "1 tess", "1tess", "1 tes", "1tes"),
    ),
    (
        "2 Tessalonicenses",
        ("2 tessalonicenses", "2tessalonicenses", "2 ts", "2ts", "2 tess", "2tess", "2 tes", "2tes"),
    ),
    ("1 Timóteo", ("1 timoteo", "1timoteo", "1 tm", "1tm", "1 tim", "1tim")),
    ("2 Timóteo", ("2 timoteo", "2timoteo", "2 tm", "2tm", "2 tim", "2tim")),
    ("Tito", ("tito", "tt", "tit")),
    ("Filemom", ("filemom", "filemon", "fm", "flm")),
    ("Hebreus", ("hebreus", "hb", "heb")),
    ("Tiago", ("tiago", "tg", "tia")),
    ("1 Pedro", ("1 pedro", "1pedro", "1 pe", "1pe", "1 ped", "1ped")),
    ("2 Pedro", ("2 pedro", "2pedro", "2 pe", "2pe", "2 ped", "2ped")),
    ("1 João", ("1 joao", "1joao", "1 jo", "1jo", "1 joa", "1joa")),
    ("2 João", ("2 joao", "2joao", "2 jo", "2jo", "2 joa", "2joa")),
    ("3 João", ("3 joao", "3joao", "3 jo", "3jo", "3 joa", "3joa")),
    ("Judas", ("judas", "jd", "jud")),
    ("Apocalipse", ("apocalipse", "ap", "apoc")),
)


def _strip_accents_lower(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", ascii_only).strip().lower()


def _build_bible_lookup() -> dict[str, str]:
    table: dict[str, str] = {}
    for spoken_name, aliases in _BIBLE_BOOKS_SPEECH:
        table[_strip_accents_lower(spoken_name)] = spoken_name
        for al in aliases:
            key = _strip_accents_lower(al)
            # Evita que 'jn' (Jonas) seja sobrescrito por João
            if key == "jn" and key in table:
                continue
            table[key] = spoken_name
    return table


_BIBLE_ALIAS_TO_SPOKEN: dict[str, str] = _build_bible_lookup()

# Captura "<Livro> <cap>:<vers>[[-–]<vers_fim> | ,<vers2>]" preservando horários reais ("às 12:10").
# Aceita prefixos numéricos (1, 2, 3, 1º, 2ª) e até 3 palavras de nome de livro (ex.: "Atos dos Apóstolos").
_BIBLE_REF_CANDIDATE_RE = re.compile(
    r"(?<![A-Za-zÀ-ÿ0-9])"
    r"(?P<book>"
    r"(?:[1-3](?:[º°ªo])?\s*)?"
    r"[A-Za-zÀ-ÿ]{2,20}\.?"
    r"(?:\s+(?:dos|de|do|da)\s+[A-Za-zÀ-ÿ]{3,20})?"
    r")"
    r"\s+"
    r"(?P<chapter>\d{1,3})"
    r"\s*:\s*"
    r"(?P<v_start>\d{1,3})"
    r"(?:"
    r"\s*[-–—]\s*(?P<v_end>\d{1,3})"
    r"|(?P<v_list>(?:\s*,\s*\d{1,3})+)"
    r")?"
    r"(?![:\d])"
)


def _resolve_spoken_bible_book(raw_book: str, chapter: int) -> str | None:
    stripped = raw_book.strip()
    has_dot = stripped.endswith(".")
    clean_raw = stripped.rstrip(".").strip()
    if not clean_raw:
        return None

    # Distinção explícita: "Jó" com acento agudo sempre é Jó
    if clean_raw.lower() == "jó":
        return "Jó"

    norm = _strip_accents_lower(clean_raw)
    # Normaliza ordinais ("1º corintios" -> "1 corintios")
    norm_clean = re.sub(r"^([1-3])[°ºªo]\s*", r"\1 ", norm)
    norm_spaced = re.sub(r"^([1-3])([a-z])", r"\1 \2", norm_clean)

    # Proteção contra falsos positivos em 2 letras comuns no PT-BR ("na 12:10", "os 10:30", "as 12:10")
    if norm_clean in _CASE_SENSITIVE_SHORT_ABBREVS:
        if not has_dot and not clean_raw[0].isupper():
            return None

    # Desambiguação "Jo" sem acento: João tem 21 capítulos, Jó tem 42
    if norm_clean == "jo":
        return "Jó" if chapter > 21 else "João"

    for cand in (norm_clean, norm_spaced, norm_clean.replace(" ", "")):
        if cand in _BIBLE_ALIAS_TO_SPOKEN:
            return _BIBLE_ALIAS_TO_SPOKEN[cand]
    return None


def normalize_biblical_references_for_speech(text: str) -> str:
    """Converte referências bíblicas ('Mateus 12:10', 'João 3:16-18') em fala natural PT-BR.

    Exemplos:
    - 'Mateus 12:10' -> 'Mateus, capítulo 12, versículo 10'
    - 'João 3:16-18' -> 'João, capítulo 3, versículos 16 a 18'
    - 'Salmos 23:1,4' -> 'Salmos, capítulo 23, versículos 1 e 4'
    - 'reunião às 12:10' -> 'reunião às 12:10' (horário real preservado!)
    """
    if not text or ":" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        raw_book = match.group("book")
        chapter = int(match.group("chapter"))
        v_start = int(match.group("v_start"))
        v_end = match.group("v_end")
        v_list = match.group("v_list")

        # Salmos tem no máximo 150 capítulos e 176 versículos
        if chapter <= 0 or chapter > 150 or v_start <= 0 or v_start > 176:
            return match.group(0)

        spoken_book = _resolve_spoken_bible_book(raw_book, chapter)
        if not spoken_book:
            return match.group(0)

        if v_end is not None:
            return f"{spoken_book}, capítulo {chapter}, versículos {v_start} a {int(v_end)}"

        if v_list:
            extras = [int(x.strip()) for x in v_list.split(",") if x.strip().isdigit()]
            all_verses = [v_start, *extras]
            if len(all_verses) == 2:
                v_txt = f"{all_verses[0]} e {all_verses[1]}"
            else:
                v_txt = ", ".join(str(v) for v in all_verses[:-1]) + f" e {all_verses[-1]}"
            return f"{spoken_book}, capítulo {chapter}, versículos {v_txt}"

        return f"{spoken_book}, capítulo {chapter}, versículo {v_start}"

    return _BIBLE_REF_CANDIDATE_RE.sub(_replace, text)


def _replace_thousands_brl(match: re.Match[str]) -> str:
    reais = match.group(1).replace(".", "")
    cents = match.group(2)
    if cents and cents != "00":
        return f"{reais} reais e {cents} centavos"
    return f"{reais} reais"


_SPOKEN_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    (r"\bUSD[-/]BRL\b", "dólar para real"),
    (r"\bEUR[-/]BRL\b", "euro para real"),
    (r"\bBTC[-/]BRL\b", "bitcoin para real"),
    (r"\bR\$\s*(\d+)[.,](\d{2})\d*\b", r"\1 reais e \2 centavos"),
    (r"\bR\$\s*(\d+)\b", r"\1 reais"),
    (r"°C\b", " graus Celsius"),
    (r"\bkm/h\b", " quilômetros por hora"),
    (r"\bGB\b", " gigabytes"),
    (r"\bMB\b", " megabytes"),
    (r"\bKB\b", " kilobytes"),
    (r"\bCPU\b", "processador"),
    (r"\bRAM\b", "memória RAM"),
    (r"\bHD\b", "agá dê"),
    (r"\bPDF\b", "pê dê éfe"),
    (r"\bLLM\b", "modelo de linguagem"),
    (r"\bTTS\b", "síntese de voz"),
    (r"\bSTT\b", "reconhecimento de voz"),
    (r"\bHUD\b", "interface visual"),
    (r"\.env\b", "arquivo de ambiente"),
    (r"config\.json\b", "arquivo de configuração"),
)


def sanitize_text_for_speech(text: str, max_chars: int | None = None) -> str:
    """Limpa e cadencia o texto para leitura natural em português sem embolar nem vazar raciocínio."""
    if not text or not text.strip():
        return ""

    # Remove qualquer bloco <think>/<thinking>/<thought>/<reasoning> ANTES da limpeza de Markdown
    cleaned = strip_model_reasoning(text)
    if not cleaned:
        return ""

    # Preserva rótulo visível de links Markdown antes de remover URLs e colchetes técnicos
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    # Remove URLs e caminhos longos de disco que deixam a fala robótica
    cleaned = _URL_RE.sub("", cleaned)
    cleaned = _WIN_PATH_RE.sub("o arquivo salvo", cleaned)
    cleaned = _UNIX_PATH_RE.sub(" o caminho configurado", cleaned)
    cleaned = _WIKILINK_RE.sub(r"\1", cleaned)

    # Converte listas e quebras de linha em pausas naturais de fala
    cleaned = _BULLET_LINE_RE.sub("", cleaned)
    cleaned = cleaned.replace("|", ". ")
    cleaned = cleaned.replace("\r\n", "\n")
    cleaned = re.sub(r"\n{2,}", ". ", cleaned)
    cleaned = cleaned.replace("\n", ". ")

    # Remove formatação Markdown antes da normalização bíblica (captura **Mateus 12:10**)
    cleaned = _MARKDOWN_DECOR_RE.sub("", cleaned)
    cleaned = re.sub(r"\[[^\]]{1,45}\]", "", cleaned)

    # Normalização Bíblica ANTES do TTS ('Mateus 12:10' -> 'Mateus, capítulo 12, versículo 10')
    cleaned = normalize_biblical_references_for_speech(cleaned)

    # Normaliza valores em reais com separador de milhar (ex.: R$ 1.500,00 -> 1500 reais) antes dos decimais simples
    cleaned = _THOUSANDS_BRL_RE.sub(_replace_thousands_brl, cleaned)
    # Expande siglas e unidades comuns para pronúncia clara em PT-BR
    for pattern, replacement in _SPOKEN_REPLACEMENTS:
        cleaned = re.sub(pattern, replacement, cleaned)

    # Converte constantes com underscore (ex.: GROQ_API_KEYS -> Groq API keys)
    cleaned = _ENV_VAR_RE.sub(lambda m: m.group(1).replace("_", " ").lower(), cleaned)
    cleaned = cleaned.replace("_", " ")
    cleaned = _SPACED_DASH_RE.sub(", ", cleaned)

    # Normaliza pontuação e espaços para ritmo fluido
    cleaned = re.sub(r"\.{2,}", ".", cleaned)
    cleaned = re.sub(r"\.\s*\.", ".", cleaned)
    cleaned = _MULTI_COMMA_RE.sub(", ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip(" ,;-")

    # Só trunca se o chamador pedir explicitamente um limite (preservando frase inteira)
    if max_chars is not None and max_chars > 0 and len(cleaned) > max_chars:
        cut = cleaned[:max_chars]
        last_stop = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        if last_stop >= int(max_chars * 0.45):
            cleaned = cut[: last_stop + 1].strip()
        else:
            last_space = cut.rfind(" ")
            cleaned = (cut[:last_space] if last_space > 0 else cut).strip(" ,;:") + "."

    return cleaned


def split_text_for_speech(
    text: str,
    chunk_chars: int = 650,
    max_total_chars: int = 6000,
) -> list[str]:
    """Divide textos longos em blocos por frase para síntese contínua sem cortar o final."""
    cleaned = sanitize_text_for_speech(text, max_chars=max_total_chars)
    if not cleaned:
        return []
    if len(cleaned) <= chunk_chars:
        return [cleaned]

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
    chunks: list[str] = []
    current = ""

    for sentence in sentences:
        if len(sentence) > chunk_chars:
            # Quebra frase excepcionalmente longa em vírgulas ou espaços
            words = sentence.split(" ")
            for word in words:
                candidate = f"{current} {word}".strip() if current else word
                if len(candidate) > chunk_chars and current:
                    chunks.append(current)
                    current = word
                else:
                    current = candidate
            continue

        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) > chunk_chars and current:
            chunks.append(current)
            current = sentence
        else:
            current = candidate

    if current:
        chunks.append(current)
    return chunks
