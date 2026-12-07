# PDF document ingestion and retrieval

This service extracts selectable text from educational PDFs, keeps each chunk
on its source page, stores the source PDF and chunks locally, and retrieves
passages with a hybrid lexical and semantic ranker. It does **not** generate
answers with an LLM. Retrieval only returns source passages and references.

## Endpoints

Upload a PDF as multipart form data:

```http
POST /documents/upload
Content-Type: multipart/form-data
```

```sh
curl -X POST http://127.0.0.1:8000/documents/upload \
  -F "file=@lecture-notes.pdf;type=application/pdf"
```

List documents with `GET /documents` and fetch metadata with
`GET /documents/{document_id}`. Search every stored document, optionally
filtering to one document:

```http
POST /documents/retrieve
Content-Type: application/json
```

```json
{
  "question": "How can I calculate a number multiplied by 9 quickly?",
  "document_id": "834c0d7ea87c482c96f8cb21f185dbc5",
  "top_k": 5
}
```

`document_id` is optional. The document-specific search is
`POST /documents/{document_id}/retrieve`, with `question` and optional `top_k`
in its JSON body. Results retain the existing document name, page number,
chunk ID/order, text, and `relevance_score` fields. Empty results return an
empty `passages` list.

Rebuild chunks and retrieval indexes for an existing stored PDF with:

```http
POST /documents/{document_id}/reindex
```

Re-indexing reads the saved source PDF and replaces that document's FTS rows,
chunks, and embeddings in one SQLite transaction. It keeps the document ID,
filename, upload timestamp, and deterministic chunk ID format. Repeating the
request does not duplicate chunks or vectors. If the embedding model is
unavailable, re-indexing still produces a valid lexical index and removes
stale vectors for replaced chunks.

## Retrieval behavior

The lexical channel remains SQLite FTS5 with BM25 candidate search and the
existing token-overlap reranking. The semantic channel uses
`sentence-transformers/all-MiniLM-L6-v2` to create normalized 384-value
vectors. The model runs on CPU. Document chunks are encoded in batches during
upload or re-indexing and vectors are stored as 1536-byte float32 blobs in
SQLite. Queries are embedded once, then compared against stored vectors with
NumPy; no vector database is used.

The lexical and semantic result lists are combined with Reciprocal Rank Fusion
(RRF, `k=60`). A high-weight rank channel favors the exact `n×9 = n×10 - n`
passage when the question asks for multiplying by nine, including natural
language paraphrases. An explicit division question also gets a rank channel
favoring passages with division terms. Generic instruction words such as
"explain" are excluded from lexical matching to reduce unrelated hits. The
semantic candidate gate defaults to cosine similarity `0.25`; this is an
initial relevance filter, not a calibrated confidence threshold. The response's
`relevance_score` is an RRF rank score when semantic
results are used, and the existing lexical score when retrieval falls back to
FTS5 alone. Neither score is a probability or confidence estimate.

The `retrieval_method` field reports `sqlite_fts5_minilm_rrf` when semantic
candidates pass the gate and participate in fusion. It reports
`sqlite_fts5_keyword_overlap` when the model is disabled, unavailable, fails,
or produces no candidate above the gate.

Chunking first uses sentence boundaries where possible, keeps page boundaries,
and falls back to word-boundary chunks for long sentences. Mathematical
expressions stay within their sentence when it fits the configured chunk size.
Existing documents keep their old chunks until explicitly re-indexed.

## Model loading and configuration

The model loader is lazy: importing the API or starting FastAPI does not import
Sentence Transformers or load weights. The first upload, re-index, or search
that needs embeddings initializes one CPU model instance, reused by subsequent
requests. Model files use the local Hugging Face cache. PDF text is embedded
locally and is not sent to an external service. If the package, cached model,
or model download is unavailable, ingestion and retrieval continue using
SQLite FTS5.

Configure these environment variables before starting the API:

- `LEARNER_DOCUMENTS_SEMANTIC_ENABLED` (default `true`)
- `LEARNER_DOCUMENTS_EMBEDDING_MODEL` (default
  `sentence-transformers/all-MiniLM-L6-v2`)
- `LEARNER_DOCUMENTS_EMBEDDING_REVISION` (default `main`)
- `LEARNER_DOCUMENTS_EMBEDDING_BATCH_SIZE` (default `32`)
- `LEARNER_DOCUMENTS_SEMANTIC_MIN_SIMILARITY` (default `0.25`)
- `LEARNER_DOCUMENTS_DB_PATH`
- `LEARNER_DOCUMENT_UPLOAD_DIR`
- `LEARNER_DOCUMENT_MAX_UPLOAD_BYTES` (default 20 MiB)
- `LEARNER_DOCUMENT_MAX_PAGES` (default 300)
- `LEARNER_DOCUMENT_CHUNK_SIZE` (default 1200 characters)
- `LEARNER_DOCUMENT_CHUNK_OVERLAP` (default 150 characters)

## Storage and migration

By default, SQLite and uploaded files are stored under the Git-ignored
`learner_model/data/runtime/` directory:

- SQLite: `learner_documents.sqlite3`
- Uploaded PDFs: `documents/uploads/{generated-document-id}.pdf`

The additive migration sets SQLite `user_version` to 1 and creates
`document_chunk_embeddings`, keyed by chunk ID, model name, and model revision.
The existing document and chunk schemas and FTS5 table remain in place. Existing
PDFs receive embeddings only when re-indexed; to re-index the Matiks PDF, call:

```sh
curl -X POST http://127.0.0.1:8000/documents/834c0d7ea87c482c96f8cb21f185dbc5/reindex
```

Scanned/image-only PDFs are rejected with an OCR-required message. OCR,
document deletion/authentication, LLM answer generation, and semantic
relevance calibration are not implemented.
