from pathlib import Path

from ccf.rag.index import KnowledgeBase, chunk_markdown

DOCS = Path(__file__).parents[1] / "docs" / "protocolos"


def test_trocea_por_apartados_con_fuente():
    md = "# Título\n\nIntro.\n\n## Apartado A\nTexto A.\n\n## Apartado B\nTexto B."
    chunks = chunk_markdown("doc.md", md)
    assert [c.section for c in chunks] == ["Título", "Apartado A", "Apartado B"]
    assert chunks[1].citation == "doc.md › Apartado A"


def test_busqueda_lexica_encuentra_protocolo_de_retrasos():
    kb = KnowledgeBase.build(str(DOCS))  # sin embeddings: búsqueda por palabras
    top, _ = kb.search("qué hago ante un retraso grave de nivel 3", k=1)[0]
    assert top.source == "01_protocolo_retrasos.md"


class FakeEmbedder:
    """Embeddings de juguete: cuenta palabras clave. Suficiente para probar el flujo."""
    VOCAB = ["retraso", "incidencia", "catenaria", "asistente"]

    def embed(self, texts):
        return [[t.lower().count(w) + 0.01 for w in self.VOCAB] for t in texts]


def test_indice_con_embeddings_se_guarda_y_recupera(tmp_path):
    kb = KnowledgeBase.build(str(DOCS), FakeEmbedder())
    kb.save(tmp_path / "idx.npz")
    kb2 = KnowledgeBase.load(str(tmp_path / "idx.npz"), FakeEmbedder())
    assert len(kb2.chunks) == len(kb.chunks)
    top, _ = kb2.search("fallo de catenaria", k=1)[0]
    assert top.source == "02_protocolo_incidencias_infraestructura.md"


def test_busqueda_lexica_encuentra_normativa_oficial_con_cita():
    kb = KnowledgeBase.build(str(DOCS))
    top, _ = kb.search("indemnización por retraso de 2 horas", k=1)[0]
    assert top.source == "04_normativa_ue_derechos_viajeros.md"
    assert "artículo 19" in top.citation
    top, _ = kb.search("¿cuándo se considera puntual un tren?", k=1)[0]
    assert top.source == "05_normativa_puntualidad.md"
