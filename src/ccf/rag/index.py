"""Base de conocimiento (RAG) sobre los documentos de docs/protocolos.

Pasos:
1. Trocear: cada documento Markdown se divide por apartados (## / ###) y,
   si un apartado es muy largo, en trozos de ~800 caracteres con solape.
   Cada trozo guarda su fuente (fichero + apartado) para poder citarla.
2. Indexar: se calcula el embedding de cada trozo con el modelo de
   embeddings y se guarda en un fichero .npz (no hace falta una base de
   datos vectorial para unos cientos de trozos).
3. Recuperar: se calcula el embedding de la pregunta y se devuelven los
   trozos más parecidos (similitud coseno).

Si no hay modelo de embeddings disponible (por ejemplo, en las pruebas),
se usa una búsqueda por palabras clave como alternativa.
"""
import json
import logging
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger("ccf.rag")

CHUNK_CHARS = 800
OVERLAP = 150


@dataclass
class Chunk:
    source: str     # nombre del fichero
    section: str    # título del apartado
    text: str

    @property
    def citation(self) -> str:
        return f"{self.source} › {self.section}"


def chunk_markdown(name: str, md: str) -> list[Chunk]:
    title = next((line[2:].strip() for line in md.splitlines() if line.startswith("# ")), name)
    parts = re.split(r"^(#{2,3} .+)$", md, flags=re.M)
    sections = [(title, parts[0])] + [(parts[i].lstrip("# ").strip(), parts[i + 1]) for i in range(1, len(parts) - 1, 2)]
    chunks = []
    for section, body in sections:
        body = "\n".join(ln for ln in body.strip().splitlines() if not ln.startswith("# ")).strip()
        if not body:
            continue
        start = 0
        while start < len(body):
            chunks.append(Chunk(name, section, body[start:start + CHUNK_CHARS]))
            start += CHUNK_CHARS - OVERLAP
    return chunks


def load_docs(docs_dir: str) -> list[Chunk]:
    chunks = []
    for path in sorted(Path(docs_dir).glob("*.md")):
        chunks += chunk_markdown(path.name, path.read_text(encoding="utf-8"))
    return chunks


def _tokens(text: str) -> set[str]:
    text = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return {w for w in re.findall(r"[a-z0-9]{3,}", text)}


# Palabras vacías: no ayudan a encontrar el apartado correcto
STOP = {"que", "qué", "quien", "cual", "como", "cómo", "para", "por", "con", "los", "las", "del", "una", "uno", "unos",
        "unas", "hay", "ante", "debo", "debe", "deben", "hacer", "hago", "dice", "sobre", "segun", "sin", "mas", "puede",
        "ser", "cuando", "cuándo", "este", "esta", "esto", "haya", "son", "the", "protocolo", "protocolos",
        "procedimiento", "procedimientos", "explica", "explicame", "dime", "pasa", "caso"}
STOP = {unicodedata.normalize("NFKD", w).encode("ascii", "ignore").decode() for w in STOP}


def _stems(text: str) -> list[str]:
    """Palabras sin acentos, recortadas a 5 letras («catenaria» y «catenarias» cuentan igual)."""
    text = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return [w[:5] for w in re.findall(r"[a-z0-9]{3,}", text) if w not in STOP]


class KnowledgeBase:
    def __init__(self, chunks: list[Chunk], vectors: np.ndarray | None = None, embedder=None) -> None:
        self.chunks, self.vectors, self.embedder = chunks, vectors, embedder

    @classmethod
    def build(cls, docs_dir: str, embedder=None) -> "KnowledgeBase":
        chunks = load_docs(docs_dir)
        vectors = None
        if embedder is not None and chunks:
            vectors = cls._normalize(np.array(embedder.embed([c.text for c in chunks]), dtype=np.float32))
        return cls(chunks, vectors, embedder)

    def save(self, path: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        np.savez(path, vectors=self.vectors if self.vectors is not None else np.empty((0, 0)),
                 chunks=json.dumps([asdict(c) for c in self.chunks]))

    @classmethod
    def load(cls, path: str, embedder=None) -> "KnowledgeBase":
        data = np.load(path)
        vectors = data["vectors"] if data["vectors"].size else None
        return cls([Chunk(**c) for c in json.loads(str(data["chunks"]))], vectors, embedder)

    def _bm25(self, query: str) -> np.ndarray:
        """Búsqueda por palabras clave con BM25: premia las palabras poco frecuentes (como «catenaria»)
        frente a las que salen en todos los documentos (como «retraso»). El título del apartado cuenta doble.
        Devuelve puntuaciones entre 0 y 1."""
        docs = [_stems(c.section) * 2 + _stems(c.text) for c in self.chunks]
        q = set(_stems(query))
        if not q:
            return np.zeros(len(docs))
        n, avg = len(docs), sum(map(len, docs)) / len(docs)
        df = {w: sum(w in set(d) for d in docs) for w in q}
        scores = []
        for d in docs:
            s = 0.0
            for w in q:
                tf = d.count(w)
                if tf:
                    idf = np.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
                    s += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(d) / avg))
            scores.append(s)
        arr = np.array(scores)
        return arr / arr.max() if arr.max() > 0 else arr

    @staticmethod
    def _normalize(m: np.ndarray) -> np.ndarray:
        return m / np.clip(np.linalg.norm(m, axis=1, keepdims=True), 1e-9, None)

    def search(self, query: str, k: int = 4, min_score: float = 0.0) -> list[tuple[Chunk, float]]:
        if not self.chunks:
            return []
        scores = None
        if self.vectors is not None and self.embedder is not None:
            try:
                q = self._normalize(np.array(self.embedder.embed([query]), dtype=np.float32))[0]
                scores = self.vectors @ q
            except Exception:  # el servidor de vectores no responde: seguimos con la búsqueda por palabras
                log.warning("No se pudo calcular el vector de la consulta; uso búsqueda por palabras clave")
        if scores is None:  # alternativa léxica (sin modelo de vectores, p. ej. en la nube)
            scores = self._bm25(query)
        order = np.argsort(-scores)[:k]
        return [(self.chunks[i], float(scores[i])) for i in order if scores[i] > min_score]


def main() -> None:
    """python -m ccf.rag.index  → (re)construye el índice."""
    from ccf.config import get_settings
    from ccf.llm import OpenAICompatibleLLM
    s = get_settings()
    if not s.embeddings_enabled:
        print("CCF_EMBED_MODEL=none: sin índice de vectores, el RAG usará búsqueda por palabras clave.")
        return
    try:
        kb = KnowledgeBase.build(s.docs_dir, OpenAICompatibleLLM())
    except Exception as exc:  # típicamente: Ollama no está arrancado o no se alcanza
        raise SystemExit(f"No se pudo crear el índice RAG: no hay conexión con el modelo de vectores en "
                         f"{s.embed_base_url or s.llm_base_url} ({exc.__class__.__name__}).") from None
    kb.save(s.index_path)
    print(f"Índice creado: {len(kb.chunks)} trozos de {len({c.source for c in kb.chunks})} documentos → {s.index_path}")


if __name__ == "__main__":
    main()
