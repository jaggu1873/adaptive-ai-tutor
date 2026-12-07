from __future__ import annotations

from io import BytesIO
import sqlite3
import sys
from types import SimpleNamespace

from fastapi.testclient import TestClient
import numpy as np
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
import pytest

from src.api.document_routes import get_document_service
from src.api.main import app
from src.documents.chunking import chunk_page_text
from src.documents.embeddings import EMBEDDING_DIMENSION, SentenceTransformerEmbedder
from src.documents.ingestion import DocumentIngestionError
from src.documents.repository import DocumentRepository
from src.documents.retrieval import HYBRID_RETRIEVAL_METHOD, RETRIEVAL_METHOD, KeywordRetriever
from src.documents.schemas import DocumentMetadata
from src.documents.service import DocumentService
from src.documents.settings import DocumentSettings


def make_pdf(page_texts: list[str]) -> bytes:
    writer = PdfWriter()
    for text in page_texts:
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream.set_data(f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def make_settings(
    root,
    *,
    chunk_size=1200,
    chunk_overlap=150,
    max_pages=300,
    max_upload_bytes=20 * 1024 * 1024,
    semantic_enabled=False,
    semantic_min_similarity=0.25,
):
    return DocumentSettings(
        database_path=root / "documents.sqlite3",
        upload_directory=root / "uploads",
        max_upload_bytes=max_upload_bytes,
        max_pages=max_pages,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        semantic_enabled=semantic_enabled,
        semantic_min_similarity=semantic_min_similarity,
    )


@pytest.fixture(scope="module")
def document_client(tmp_path_factory):
    root = tmp_path_factory.mktemp("document-api")
    service = DocumentService(settings=make_settings(root))
    app.dependency_overrides[get_document_service] = lambda: service
    try:
        with TestClient(app) as client:
            yield client, service
    finally:
        app.dependency_overrides.pop(get_document_service, None)


def upload(client, content: bytes, filename="lecture.pdf"):
    return client.post(
        "/documents/upload",
        files={"file": (filename, content, "application/pdf")},
    )


def test_valid_multi_page_pdf_upload_and_metadata(document_client):
    client, service = document_client
    response = upload(client, make_pdf(["Neuron inputs carry information.", "Weights scale each neuron input."]))

    assert response.status_code == 201
    document = response.json()
    assert document["filename"] == "lecture.pdf"
    assert document["page_count"] == 2
    assert document["chunk_count"] == 2
    assert document["extracted_character_count"] > 0
    assert document["document_id"]
    assert document["uploaded_at"].endswith("Z") or "+00:00" in document["uploaded_at"]
    assert (service.settings.upload_directory / f"{document['document_id']}.pdf").is_file()


def test_invalid_and_empty_pdf_uploads_are_rejected(document_client):
    client, _service = document_client
    assert upload(client, b"This is not a PDF").status_code == 400
    assert upload(client, b"").status_code == 400
    unreadable = upload(client, b"%PDF-1.4\nnot a valid PDF document\n%%EOF")
    assert unreadable.status_code == 400


def test_user_filename_is_metadata_only_and_cannot_control_storage_path(document_client):
    client, service = document_client
    response = upload(client, make_pdf(["Safe document storage."]), r"..\..\private.pdf")
    assert response.status_code == 201
    document = response.json()
    assert document["filename"] == "private.pdf"
    assert (service.settings.upload_directory / f"{document['document_id']}.pdf").is_file()
    assert not (service.settings.upload_directory.parent / "private.pdf").exists()


def test_blank_or_scanned_pdf_reports_ocr_limitation(document_client):
    client, _service = document_client
    response = upload(client, make_pdf([""]))
    assert response.status_code == 422
    assert "OCR" in response.json()["detail"]


def test_chunking_overlap_stays_at_word_boundaries():
    chunks = chunk_page_text(
        "alpha beta gamma delta epsilon",
        chunk_size=15,
        overlap=5,
    )
    assert chunks == ["alpha beta", "beta gamma", "gamma delta", "delta epsilon"]
    assert "beta" in chunks[0] and "beta" in chunks[1]
    assert "gamma" in chunks[1] and "gamma" in chunks[2]
    assert all(len(chunk) <= 15 for chunk in chunks)


def test_chunking_keeps_mathematical_sentence_together_when_possible():
    expression = "Multiply by 9: n times 9 equals n times 10 minus n."
    chunks = chunk_page_text(
        "Intro sentence. " + expression + " A separate follow-up sentence.",
        chunk_size=80,
        overlap=10,
    )
    assert any(expression in chunk for chunk in chunks)
    assert all(len(chunk) <= 80 for chunk in chunks)


def test_embedding_model_is_loaded_lazily(tmp_path):
    embedder = SentenceTransformerEmbedder(
        model_name="sentence-transformers/all-MiniLM-L6-v2",
        model_revision="main",
    )
    service = DocumentService(settings=make_settings(tmp_path, semantic_enabled=True))

    assert embedder._model is None
    assert service.embedder is not None
    assert service.embedder._model is None


def test_embedding_model_is_loaded_from_cache_without_network_retries(monkeypatch):
    received = {}

    class LocalModel:
        def eval(self):
            return None

    def load_model(*args, **kwargs):
        received.update(kwargs)
        return LocalModel()

    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=load_model))
    embedder = SentenceTransformerEmbedder(
        model_name="sentence-transformers/all-MiniLM-L6-v2",
        model_revision="main",
    )

    assert isinstance(embedder._get_model(), LocalModel)
    assert received["local_files_only"] is True


def test_chunking_configuration_is_used_and_page_numbers_are_preserved(document_client):
    client, _service = document_client
    text = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu"
    response = upload(client, make_pdf([text, "Neuron weights multiply inputs and produce a weighted sum."]))
    document_id = response.json()["document_id"]

    result = client.post(
        f"/documents/{document_id}/retrieve",
        json={"question": "neuron weights inputs", "top_k": 5},
    )
    assert result.status_code == 200
    assert result.json()["passages"][0]["page_number"] == 2
    assert all(item["document_id"] == document_id for item in result.json()["passages"])


def test_document_and_chunks_persist_across_repository_connections(tmp_path):
    repository = DocumentRepository(tmp_path / "documents.sqlite3")
    metadata = DocumentMetadata(
        document_id="a" * 32,
        filename="persist.pdf",
        uploaded_at="2026-12-07T10:00:00Z",
        page_count=1,
        chunk_count=1,
        extracted_character_count=25,
    )
    repository.add_document(
        metadata,
        storage_key=f"{metadata.document_id}.pdf",
        chunks=[
            {
                "chunk_id": f"{metadata.document_id}:000001",
                "chunk_order": 1,
                "page_number": 1,
                "text": "Neurons receive input signals.",
            }
        ],
    )

    reconnected_repository = DocumentRepository(tmp_path / "documents.sqlite3")
    assert reconnected_repository.get_document(metadata.document_id) == metadata
    persisted_passages = KeywordRetriever(reconnected_repository).retrieve(
        question="neurons input signals",
        document_id=metadata.document_id,
    )
    assert len(persisted_passages) == 1
    assert persisted_passages[0].chunk_id == f"{metadata.document_id}:000001"


class DeterministicSemanticEmbedder:
    """Small deterministic semantic fixture; no model or network is used."""

    model_name = "fixture/minilm-384"
    model_revision = "test-v1"

    def encode(self, texts: list[str]):
        vectors = []
        for text in texts:
            lowered = text.casefold()
            if "lcm" in lowered or "least common multiple" in lowered:
                axis = 2
            elif "photosynthesis" in lowered:
                axis = 3
            elif "quantum" in lowered or "entanglement" in lowered:
                axis = 4
            elif "divid" in lowered or "quotient" in lowered:
                axis = 1
            elif "multiply" in lowered or "multiplied" in lowered or "nine" in lowered or "9" in lowered:
                axis = 0
            else:
                axis = 5
            vector = np.zeros(EMBEDDING_DIMENSION, dtype=np.float32)
            vector[axis] = 1.0
            vectors.append(vector)
        return np.stack(vectors)


class UnavailableEmbedder:
    model_name = "fixture/unavailable"
    model_revision = "test-v1"

    def encode(self, texts: list[str]):
        raise OSError("fixture model unavailable")


def _semantic_service(root, embedder=None):
    return DocumentService(
        settings=make_settings(root, semantic_enabled=True),
        embedder=embedder or DeterministicSemanticEmbedder(),
    )


def _matiks_fixture_pdf():
    pages = [f"Matiks arithmetic notes for practice section {page_number}." for page_number in range(1, 17)]
    pages[6] = "Math shortcut. Multiply by 9: n times 9 equals n times 10 minus n."
    pages[8] = "To divide a number by 9, use division and check the quotient by multiplying it back by 9."
    pages[15] = (
        "The least common multiple (LCM) is the smallest positive integer that is a multiple of each given number."
    )
    return make_pdf(pages)


@pytest.mark.parametrize(
    "question,expected_page",
    [
        ("How can I calculate a number multiplied by 9 quickly?", 7),
        ("Multiply by 9: n×9 = n×10 - n", 7),
        ("What's a quick way to multiply by nine?", 7),
        ("How do I divide a number by 9?", 9),
        ("How do I calculate the LCM?", 16),
    ],
)
def test_hybrid_retrieval_handles_paraphrases_and_math_intent(tmp_path, question, expected_page):
    service = _semantic_service(tmp_path)
    metadata = service.upload(filename="Matiks_fixture.pdf", file_bytes=_matiks_fixture_pdf())

    result = service.retrieve(question=question, document_id=metadata.document_id)

    assert result.retrieval_method == HYBRID_RETRIEVAL_METHOD
    assert result.passages
    assert result.passages[0].page_number == expected_page
    assert result.passages[0].chunk_id.startswith(f"{metadata.document_id}:")


@pytest.mark.parametrize("question", ["Explain photosynthesis.", "Explain quantum entanglement."])
def test_hybrid_retrieval_rejects_unrelated_queries(tmp_path, question):
    service = _semantic_service(tmp_path)
    metadata = service.upload(filename="Matiks_fixture.pdf", file_bytes=_matiks_fixture_pdf())

    result = service.retrieve(question=question, document_id=metadata.document_id)

    assert result.passages == []
    assert result.retrieval_method == RETRIEVAL_METHOD


def test_embeddings_persist_and_document_filter_applies_to_semantic_search(tmp_path):
    service = _semantic_service(tmp_path)
    first = service.upload(filename="Matiks_fixture.pdf", file_bytes=_matiks_fixture_pdf())
    second = service.upload(
        filename="other.pdf",
        file_bytes=make_pdf(["This lesson explains the least common multiple (LCM)."]),
    )
    repository = DocumentRepository(service.settings.database_path)

    assert repository.count_embeddings(
        document_id=first.document_id,
        model_name=service.settings.embedding_model,
        model_revision=service.settings.embedding_revision,
    ) == first.chunk_count
    assert repository.count_embeddings(document_id=second.document_id) == second.chunk_count

    reconnected_service = DocumentService(
        settings=service.settings,
        repository=DocumentRepository(service.settings.database_path),
        embedder=DeterministicSemanticEmbedder(),
    )
    filtered = reconnected_service.retrieve(
        question="How do I calculate the LCM?",
        document_id=first.document_id,
    )
    assert filtered.passages
    assert all(passage.document_id == first.document_id for passage in filtered.passages)
    unfiltered = reconnected_service.retrieve(question="How do I calculate the LCM?")
    assert {passage.document_id for passage in unfiltered.passages} == {
        first.document_id,
        second.document_id,
    }


def test_reindex_is_transactional_and_duplicate_safe(tmp_path):
    service = _semantic_service(tmp_path)
    metadata = service.upload(filename="Matiks_fixture.pdf", file_bytes=_matiks_fixture_pdf())
    before = service.retrieve(
        question="How can I calculate a number multiplied by 9 quickly?",
        document_id=metadata.document_id,
    )
    repository = DocumentRepository(service.settings.database_path)
    before_ids = [passage.chunk_id for passage in before.passages]
    before_count = repository.count_embeddings(document_id=metadata.document_id)

    first_reindexed = service.reindex(metadata.document_id)
    second_reindexed = service.reindex(metadata.document_id)
    after = service.retrieve(
        question="How can I calculate a number multiplied by 9 quickly?",
        document_id=metadata.document_id,
    )

    assert first_reindexed.uploaded_at == metadata.uploaded_at
    assert second_reindexed == first_reindexed
    assert repository.count_embeddings(document_id=metadata.document_id) == before_count
    assert [passage.chunk_id for passage in after.passages] == before_ids
    assert after.passages[0].page_number == 7

    with sqlite3.connect(service.settings.database_path) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM document_chunks WHERE document_id = ?", (metadata.document_id,)
        ).fetchone()[0] == first_reindexed.chunk_count


def test_reindex_api_rebuilds_existing_document_without_duplicate_chunks(document_client):
    client, service = document_client
    uploaded = upload(client, _matiks_fixture_pdf(), "Matiks_fixture.pdf").json()
    document_id = uploaded["document_id"]

    first = client.post(f"/documents/{document_id}/reindex")
    second = client.post(f"/documents/{document_id}/reindex")

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["chunk_count"] == uploaded["chunk_count"]
    with sqlite3.connect(service.settings.database_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM document_chunks WHERE document_id = ?", (document_id,)
        ).fetchone()[0] == uploaded["chunk_count"]


def test_unavailable_model_keeps_upload_and_lexical_retrieval_working(tmp_path):
    service = _semantic_service(tmp_path, embedder=UnavailableEmbedder())
    metadata = service.upload(
        filename="lecture.pdf",
        file_bytes=make_pdf(["Neuron inputs combine with weights to produce a weighted sum."]),
    )

    result = service.retrieve(
        question="How do neuron inputs combine with weights?",
        document_id=metadata.document_id,
    )

    assert result.retrieval_method == RETRIEVAL_METHOD
    assert result.passages
    assert "weights" in result.passages[0].text.lower()
    assert DocumentRepository(service.settings.database_path).count_embeddings() == 0


def test_retrieval_ranks_relevant_passages_and_returns_empty_for_irrelevant_query(document_client):
    client, _service = document_client
    uploaded = upload(
        client,
        make_pdf(["A neuron receives inputs and combines them with weights.", "A classroom has desks and a whiteboard."]),
    ).json()
    response = client.post(
        "/documents/retrieve",
        json={
            "question": "How do neuron inputs combine with weights?",
            "document_id": uploaded["document_id"],
            "top_k": 3,
        },
    )
    assert response.status_code == 200
    result = response.json()
    assert result["retrieval_method"] == "sqlite_fts5_keyword_overlap"
    assert result["passages"][0]["document_id"] == uploaded["document_id"]
    assert result["passages"][0]["page_number"] == 1
    assert "neuron" in result["passages"][0]["text"].lower()

    irrelevant = client.post(
        "/documents/retrieve",
        json={
            "question": "quantum entanglement photon",
            "document_id": uploaded["document_id"],
            "top_k": 3,
        },
    )
    assert irrelevant.status_code == 200
    assert irrelevant.json()["passages"] == []


def test_retrieval_document_filter_limits_results(document_client):
    client, _service = document_client
    first = upload(client, make_pdf(["Neurons carry input signals."]), "first.pdf").json()
    second = upload(client, make_pdf(["Neurons combine weighted input signals."]), "second.pdf").json()

    all_results = client.post("/documents/retrieve", json={"question": "neuron input signals"}).json()
    filtered = client.post(
        "/documents/retrieve",
        json={"question": "neuron input signals", "document_id": first["document_id"]},
    ).json()
    assert {passage["document_id"] for passage in all_results["passages"]} >= {
        first["document_id"], second["document_id"]
    }
    assert filtered["document_filter"] == first["document_id"]
    assert {passage["document_id"] for passage in filtered["passages"]} == {first["document_id"]}


def test_invalid_document_ids_and_empty_queries_are_rejected(document_client):
    client, _service = document_client
    assert client.get("/documents/not-a-valid-document-id").status_code == 422
    assert client.get(f"/documents/{'0' * 32}").status_code == 404
    assert client.post(
        "/documents/retrieve",
        json={"question": "   "},
    ).status_code == 422
    assert client.post(
        f"/documents/{'0' * 32}/retrieve",
        json={"question": "neuron"},
    ).status_code == 404


def test_upload_size_and_page_limits(tmp_path):
    small_limits = make_settings(tmp_path, max_upload_bytes=32, max_pages=1)
    service = DocumentService(settings=small_limits)
    with pytest.raises(DocumentIngestionError) as file_error:
        service.upload(filename="large.pdf", file_bytes=b"%PDF-1.4" + b"x" * 40)
    assert getattr(file_error.value, "status_code", None) == 413

    one_page_settings = make_settings(tmp_path / "pages", max_pages=1)
    page_limited_service = DocumentService(settings=one_page_settings)
    with pytest.raises(DocumentIngestionError) as page_error:
        page_limited_service.upload(filename="two-pages.pdf", file_bytes=make_pdf(["one", "two"]))
    assert getattr(page_error.value, "status_code", None) == 413
