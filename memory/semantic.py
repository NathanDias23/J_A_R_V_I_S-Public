"""Motor de Busca Semântica Híbrida (FTS5 + Embeddings Vetoriais Locais + RRF) sem peso no boot."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import struct
from urllib.error import URLError
from urllib.request import Request, urlopen

from core.models import local_now
from core.router import normalize_text

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:
    _np = None

VECTOR_DIM = 256

# Clusters conceituais PT-BR para captura semântica mesmo quando o usuário usa sinônimos sem overlap lexical
_CONCEPT_CLUSTERS: dict[str, tuple[str, ...]] = {
    "concept_finance": (
        "receita", "faturamento", "dinheiro", "grana", "lucro", "venda", "vendas",
        "pagamento", "boleto", "pix", "investimento", "financeiro", "financas", "caixa", "faturei", "faturar",
    ),
    "concept_business_client": (
        "cliente", "clientes", "proposta", "orcamento", "contrato", "comercial",
        "projeto", "entrega", "negocio", "negocios", "parceria", "escopo", "reuniao",
    ),
    "concept_affiliates": (
        "afiliado", "afiliados", "oferta", "ofertas", "cupom", "promocao", "desconto",
        "comissao", "produto", "marketplace", "amazon", "mercadolivre", "shopee", "campanha",
    ),
    "concept_automation": (
        "automacao", "automatizar", "rpa", "robo", "script", "workflow", "pipeline",
        "agendar", "agendamento", "cron", "rotina", "bot", "tarefa",
    ),
    "concept_engineering": (
        "codigo", "programacao", "software", "arquitetura", "sistema", "python",
        "typescript", "rust", "docker", "api", "bug", "erro", "teste", "deploy", "banco", "sqlite",
    ),
    "concept_spiritual": (
        "biblia", "deus", "jesus", "cristo", "fe", "oracao", "devocional", "salmo",
        "proverbio", "sabedoria", "espiritual", "igreja", "versiculo", "escrituras",
    ),
    "concept_productivity": (
        "foco", "disciplina", "habito", "habitos", "meta", "metas", "produtividade",
        "estudo", "estudar", "aprender", "planejamento", "prioridade", "lembrete", "agenda",
    ),
    "concept_pc_system": (
        "computador", "pc", "windows", "disco", "memoria", "ram", "cpu", "lixeira",
        "pasta", "arquivo", "limpeza", "temporarios", "backup", "hd", "externo",
    ),
}

_WORD_TO_CONCEPTS: dict[str, list[str]] = {}
for _cid, _words in _CONCEPT_CLUSTERS.items():
    for _w in _words:
        _WORD_TO_CONCEPTS.setdefault(_w, []).append(_cid)

_PT_STOPWORDS = {
    "de", "da", "do", "das", "dos", "em", "no", "na", "nos", "nas", "para", "por",
    "com", "sem", "que", "qual", "quais", "como", "onde", "quando", "uma", "uns",
    "umas", "isso", "isto", "esse", "essa", "aqui", "ali", "mais", "menos", "muito",
    "sobre", "voce", "meu", "minha", "meus", "minhas", "seu", "sua", "pra",
}


def _stable_slot(feature: str, dim: int = VECTOR_DIM) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    val = int.from_bytes(digest[:4], "little")
    sign = 1.0 if (digest[4] & 1) == 0 else -1.0
    return val % dim, sign


def _stem_pt(word: str) -> str:
    w = word
    for suffix in ("amentos", "imento", "acoes", "acao", "mente", "ando", "endo", "indo", "ores", "avel", "ivel", "ar", "er", "ir", "es", "s"):
        if len(w) > len(suffix) + 3 and w.endswith(suffix):
            return w[: -len(suffix)]
    return w


class LocalSemanticEmbedder:
    """Gera vetores semânticos normalizados (local instantâneo + suporte opcional a Ollama embeddings)."""

    def __init__(
        self,
        ollama_base_url: str = "",
        ollama_embed_model: str = "nomic-embed-text",
        use_ollama: bool = False,
    ) -> None:
        self._ollama_url = (ollama_base_url or "").strip().rstrip("/")
        if self._ollama_url.endswith("/v1"):
            self._ollama_url = self._ollama_url[:-3]
        self._ollama_model = ollama_embed_model
        self._use_ollama = bool(use_ollama and self._ollama_url)
        self._model_name = "local-ptbr-concept-256"

    @property
    def model_name(self) -> str:
        return self._model_name

    def embed(self, text: str) -> list[float]:
        """Retorna vetor L2-normalizado para o texto informado (usa Ollama se ativo e online; caso contrário local)."""
        if self._use_ollama:
            vec = self._try_ollama_embed(text)
            if vec:
                self._model_name = f"ollama:{self._ollama_model}"
                return vec
        return self.embed_local(text)

    def _try_ollama_embed(self, text: str) -> list[float] | None:
        if not self._ollama_url or not text.strip():
            return None
        try:
            body = json.dumps({"model": self._ollama_model, "prompt": text[:1500]}).encode("utf-8")
            req = Request(
                f"{self._ollama_url}/api/embeddings",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(req, timeout=1.8) as resp:  # noqa: S310
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            emb = data.get("embedding")
            if isinstance(emb, list) and len(emb) >= 32:
                floats = [float(x) for x in emb]
                norm = math.sqrt(sum(x * x for x in floats))
                return [x / norm for x in floats] if norm > 1e-9 else None
        except (URLError, OSError, ValueError, json.JSONDecodeError):
            return None
        return None

    @staticmethod
    def embed_local(text: str, dim: int = VECTOR_DIM) -> list[float]:
        """Embedding determinístico PT-BR combinando conceitos, radicais e n-gramas de caracteres."""
        norm_text = normalize_text(text or "")
        if not norm_text:
            return [0.0] * dim

        vec = [0.0] * dim
        tokens = [
            t for t in re.findall(r"[a-z0-9]{2,}", norm_text) if t not in _PT_STOPWORDS
        ]
        if not tokens:
            tokens = re.findall(r"[a-z0-9]+", norm_text)

        for tok in tokens[:80]:
            # 1) Palavra exata
            idx, sign = _stable_slot(f"w:{tok}", dim)
            vec[idx] += sign * 1.4
            # 2) Radical PT-BR aproximado
            stem = _stem_pt(tok)
            s_idx, s_sign = _stable_slot(f"s:{stem}", dim)
            vec[s_idx] += s_sign * 1.6
            # 3) Conceitos semânticos (sinônimos e domínios)
            for cid in _WORD_TO_CONCEPTS.get(tok, ()):
                c_idx, c_sign = _stable_slot(f"c:{cid}", dim)
                vec[c_idx] += c_sign * 2.5
            # 4) Subpalavras (char 3-grams) para tolerar variações morfológicas e erros leves de digitação
            if len(tok) >= 4:
                padded = f"^{tok}$"
                for i in range(len(padded) - 2):
                    g = padded[i : i + 3]
                    g_idx, g_sign = _stable_slot(f"g:{g}", dim)
                    vec[g_idx] += g_sign * 0.45

        mag = math.sqrt(sum(v * v for v in vec))
        if mag > 1e-9:
            inv = 1.0 / mag
            vec = [v * inv for v in vec]
        return vec


def pack_vector(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def unpack_vector(blob: bytes) -> list[float]:
    count = len(blob) // 4
    if count <= 0:
        return []
    return list(struct.unpack(f"<{count}f", blob[: count * 4]))


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    if _np is not None:
        va = _np.asarray(a, dtype=_np.float32)
        vb = _np.asarray(b, dtype=_np.float32)
        return float(_np.dot(va, vb))
    return float(sum(x * y for x, y in zip(a, b, strict=True)))


def reciprocal_rank_fusion(
    lexical_ids: list[int],
    semantic_hits: list[tuple[int, float]],
    k: int = 35,
    limit: int = 10,
) -> list[int]:
    """Combina ranking lexical (FTS5 BM25) com ranking vetorial semântico via Reciprocal Rank Fusion."""
    scores: dict[int, float] = {}
    for rank, item_id in enumerate(lexical_ids, start=1):
        scores[item_id] = scores.get(item_id, 0.0) + 1.25 / (k + rank)
    for rank, (item_id, sim) in enumerate(semantic_hits, start=1):
        scores[item_id] = scores.get(item_id, 0.0) + (1.0 + max(0.0, sim)) / (k + rank)
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    return [item_id for item_id, _ in ranked[: max(1, limit)]]


class HybridSemanticIndex:
    """Persistência SQLite leve de vetores semânticos acoplável ao MemoryManager e ao KnowledgeBase."""

    def __init__(self, embedder: LocalSemanticEmbedder | None = None) -> None:
        self.embedder = embedder or LocalSemanticEmbedder()

    @staticmethod
    def ensure_schema(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS semantic_vectors (
                source_type TEXT NOT NULL,
                source_id INTEGER NOT NULL,
                model TEXT NOT NULL,
                vec BLOB NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (source_type, source_id)
            );
            CREATE INDEX IF NOT EXISTS idx_sem_vec_type ON semantic_vectors(source_type);
            """
        )

    def upsert(self, conn: sqlite3.Connection, source_type: str, source_id: int, text: str) -> None:
        if source_id <= 0 or not text.strip():
            return
        vec = self.embedder.embed(text)
        conn.execute(
            """
            INSERT INTO semantic_vectors (source_type, source_id, model, vec, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source_type, source_id) DO UPDATE SET
                model = excluded.model,
                vec = excluded.vec,
                updated_at = excluded.updated_at
            """,
            (
                source_type,
                int(source_id),
                self.embedder.model_name,
                pack_vector(vec),
                local_now().isoformat(timespec="seconds"),
            ),
        )

    def delete(self, conn: sqlite3.Connection, source_type: str, source_id: int) -> None:
        conn.execute(
            "DELETE FROM semantic_vectors WHERE source_type = ? AND source_id = ?",
            (source_type, int(source_id)),
        )

    def search_similar(
        self,
        conn: sqlite3.Connection,
        source_type: str,
        query: str,
        limit: int = 10,
        min_score: float = 0.24,
    ) -> list[tuple[int, float]]:
        q_vec = self.embedder.embed(query)
        if not any(q_vec):
            return []
        rows = conn.execute(
            "SELECT source_id, vec FROM semantic_vectors WHERE source_type = ?",
            (source_type,),
        ).fetchall()
        if not rows:
            return []

        scored: list[tuple[int, float]] = []
        if _np is not None:
            qv = _np.asarray(q_vec, dtype=_np.float32)
            q_len = len(q_vec)
            for r in rows:
                blob = r["vec"]
                if not blob or len(blob) != q_len * 4:
                    continue
                dv = _np.frombuffer(blob, dtype=_np.float32)
                sim = float(_np.dot(qv, dv))
                if sim >= min_score:
                    scored.append((int(r["source_id"]), sim))
        else:
            for r in rows:
                dv = unpack_vector(r["vec"])
                sim = cosine_similarity(q_vec, dv)
                if sim >= min_score:
                    scored.append((int(r["source_id"]), sim))

        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[: max(1, limit)]
