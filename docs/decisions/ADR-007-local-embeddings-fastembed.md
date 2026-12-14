# ADR-007: Local Embeddings with fastembed and Hybrid Retrieval

## Status
Accepted

## Context
Groq provides fast LLM inference but does not expose an embeddings API endpoint. Historical incident RAG needs deterministic, low-latency embeddings without adding another paid API dependency, and retrieval mode selection (semantic vs keyword vs hybrid RRF) must be backed by measured Recall@5 and MRR on a labelled probe set.

## Decision
Use `fastembed` (ONNX CPU inference) with `BAAI/bge-small-en-v1.5` (384 dimensions) cached on a Docker volume (`EMBEDDING_CACHE_DIR=/models`), using passage embeddings for stored incidents and query embeddings for search queries. Implement three retrieval modes over `platform-db`:
- `semantic`: pgvector cosine distance (`<=>`) with an HNSW index (`vector_cosine_ops`).
- `keyword`: PostgreSQL full-text search over generated `search_tsv` with OR semantics and `ts_rank_cd`.
- `hybrid`: Reciprocal Rank Fusion (`k = 60`) combining semantic and keyword rankings.

Default active retrieval mode is `hybrid`, selected based on measured evaluation (`evaluation/retrieval_eval.py` on 60 synthetic incidents and 30 independently phrased probes with `BAAI/bge-small-en-v1.5`, 26 graded + 4 no-relevant):

| Mode | Recall@5 | MRR | nDCG@5 | No-Relevant FP Rate |
| --- | --- | --- | --- | --- |
| `semantic` | `0.6731` | `0.8763` | `0.7905` | `0.00` (>= 0.72) |
| `keyword` | `0.6731` | `0.9038` | `0.8068` | `1.00` (>= 1.50) |
| `hybrid` (RRF k=60) | **`0.7500`** | **`0.9404`** | **`0.8542`** | `1.00` (>= 0.025) |

Note on negative probes: raw RRF rank scores assign ~0.032 to top-ranked results regardless of cosine distance, so future iterations should pair RRF with a minimum semantic cosine floor.

## Alternatives considered
- External OpenAI/Cohere embeddings API: introduces another API key and network failure mode.
- Full PyTorch `sentence-transformers`: significantly larger Docker image and RAM footprint.

## Consequences
- Lightweight CPU-only embeddings with zero recurring cost.
- Model weights download once on first run and persist via cache volume.
- Retrieval mode choice is empirically auditable in `docs/case_study/retrieval-evaluation.md`.
