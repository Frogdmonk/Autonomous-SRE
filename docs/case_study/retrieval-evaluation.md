# Historical Incident Retrieval Evaluation

## Setup

- **Date (UTC)**: 2026-12-13T20:05:37.612302+00:00
- **Git commit SHA**: `uncommitted`
- **Backend**: `in-memory-fastembed`
- **Embedding model**: `BAAI/bge-small-en-v1.5` (384 dims)
- **Historical corpus size**: 60 synthetic incidents
- **Probe set size**: 30 probes (26 graded, 4 no-relevant)
- **Measured best mode**: `hybrid`

## Results (k = 5)

| Mode | Recall@5 | MRR | nDCG@5 | No-Relevant FP Rate (threshold) | Graded n |
| --- | --- | --- | --- | --- | --- |
| `semantic` | 0.6731 | 0.8763 | 0.7905 | 0.00 (>= 0.72) | 26 |
| `keyword` | 0.6731 | 0.9038 | 0.8068 | 1.00 (>= 1.5) | 26 |
| `hybrid` | 0.7500 | 0.9212 | 0.8446 | 0.00 (>= 0.025) | 26 |

## Per-Probe Breakdown (Hybrid RRF)

| Probe | Expected IDs | Top-5 Retrieved | Recall@5 | MRR |
| --- | --- | --- | --- | --- |
| `probe-01` | `hist-sq-01, hist-sq-05` | `hist-sq-01, hist-sq-06, hist-sq-08, hist-sq-10, hist-sq-05` | 1.00 | 1.00 |
| `probe-02` | `hist-sq-02, hist-sq-09` | `hist-sq-07, hist-sq-10, hist-re-12, hist-sq-03, hist-sq-02` | 0.50 | 0.20 |
| `probe-03` | `hist-sq-03, hist-sq-01` | `hist-sq-03, hist-sq-10, hist-sq-01, hist-db-01, hist-db-04` | 1.00 | 1.00 |
| `probe-04` | `hist-sq-04, hist-sq-08` | `hist-sq-04, hist-re-02, hist-sq-11, hist-sq-01, hist-sq-03` | 0.50 | 1.00 |
| `probe-05` | `hist-sq-05, hist-sq-03` | `hist-sq-05, hist-sq-03, hist-sq-01, hist-sq-10, hist-db-04` | 1.00 | 1.00 |
| `probe-06` | `hist-sq-06, hist-sq-11` | `hist-sq-06, hist-sq-03, hist-sq-01, hist-sq-11, hist-sq-12` | 1.00 | 1.00 |
| `probe-07` | `hist-sq-07, hist-sq-02` | `hist-sq-07, hist-df-06, hist-df-10, hist-sq-03, hist-db-10` | 0.50 | 1.00 |
| `probe-08` | `hist-sq-10, hist-sq-02` | `hist-sq-10, hist-re-03, hist-sq-07, hist-sq-03, hist-re-12` | 0.50 | 1.00 |
| `probe-09` | `hist-sq-11, hist-sq-06` | `hist-sq-11, hist-sq-05, hist-sq-03, hist-sq-12, hist-bd-07` | 0.50 | 1.00 |
| `probe-10` | `hist-bd-01, hist-bd-06` | `hist-bd-01, hist-df-01, hist-bd-09, hist-df-07, hist-db-12` | 0.50 | 1.00 |
| `probe-11` | `hist-bd-02, hist-bd-10` | `hist-bd-02, hist-bd-11, hist-bd-09, hist-sq-12, hist-bd-10` | 1.00 | 1.00 |
| `probe-12` | `hist-bd-03, hist-bd-09` | `hist-bd-03, hist-bd-09, hist-bd-05` | 1.00 | 1.00 |
| `probe-13` | `hist-bd-04, hist-bd-11` | `hist-bd-04, hist-df-07, hist-df-09, hist-bd-11, hist-db-11` | 1.00 | 1.00 |
| `probe-14` | `hist-bd-08, hist-bd-05` | `hist-bd-08, hist-bd-11, hist-bd-05, hist-sq-08, hist-bd-12` | 1.00 | 1.00 |
| `probe-15` | `hist-bd-11, hist-bd-02` | `hist-bd-11, hist-bd-01, hist-bd-06, hist-bd-12, hist-df-12` | 0.50 | 1.00 |
| `probe-16` | `hist-db-01, hist-db-12` | `hist-bd-05, hist-db-03, hist-db-08, hist-db-01, hist-db-02` | 0.50 | 0.25 |
| `probe-17` | `hist-db-02, hist-db-03` | `hist-db-02, hist-db-09, hist-db-01, hist-db-05, hist-db-06` | 0.50 | 1.00 |
| `probe-18` | `hist-db-04, hist-db-06` | `hist-db-04, hist-df-07, hist-sq-03, hist-re-10, hist-re-12` | 0.50 | 1.00 |
| `probe-19` | `hist-db-05, hist-db-08` | `hist-db-05, hist-db-02, hist-db-09, hist-db-06, hist-db-11` | 0.50 | 1.00 |
| `probe-20` | `hist-db-11, hist-db-08` | `hist-db-09, hist-db-11, hist-sq-01, hist-sq-08, hist-db-02` | 0.50 | 0.50 |
| `probe-21` | `hist-re-01, hist-re-12` | `hist-re-01, hist-re-05, hist-re-12, hist-re-11, hist-re-10` | 1.00 | 1.00 |
| `probe-22` | `hist-re-02, hist-re-09` | `hist-re-02, hist-sq-04` | 0.50 | 1.00 |
| `probe-23` | `hist-re-07, hist-re-03` | `hist-re-07, hist-sq-12, hist-db-09, hist-re-03, hist-re-12` | 1.00 | 1.00 |
| `probe-24` | `hist-df-01, hist-df-12` | `hist-df-01, hist-db-12, hist-df-10, hist-df-12, hist-df-11` | 1.00 | 1.00 |
| `probe-25` | `hist-df-02, hist-df-04` | `hist-df-02, hist-df-06, hist-df-04, hist-sq-03, hist-df-03` | 1.00 | 1.00 |
| `probe-26` | `hist-df-08, hist-df-06` | `hist-df-08, hist-df-06, hist-df-10, hist-df-03, hist-df-01` | 1.00 | 1.00 |

## Limitations

- All 60 historical incidents and 30 retrieval probes are **synthetic and self-authored**.
- Dataset size (`n = 26` graded probes, `n = 4` negative probes) is small; metrics confirm pipeline behaviour rather than real-world production accuracy.
- Retrieved prior incidents are passed to the investigation agent strictly as non-authoritative prior context (`<historical_prior_cases>`), never as live evidence.
