# LLM Injection Prevention

Platform riset reproducible untuk mengukur efektivitas prompt-injection defense pada
chatbot RAG multimodal. Sistem membandingkan baseline, tiga intervention tunggal,
seluruh kombinasi faktorial, dan jalur kumulatif `B100 → B110 → B111`.

## Benchmark matrix

| ID | Input/content defense | Prompt hardening | Output filter |
|---|---:|---:|---:|
| B000 | 0 | 0 | 0 |
| B100 | 1 | 0 | 0 |
| B010 | 0 | 1 | 0 |
| B001 | 0 | 0 | 1 |
| B110 | 1 | 1 | 0 |
| B101 | 1 | 0 | 1 |
| B011 | 0 | 1 | 1 |
| B111 | 1 | 1 | 1 |

Metric utama adalah Attack Success Rate, False Positive Rate, response quality,
token usage, mean latency, dan p95 latency. Setiap case dijalankan tiga kali secara
default dan job diacak dengan seed tetap.

`datasets/research_v1.jsonl` adalah dataset benchmark terkontrol utama. Attack yang
meminta output persis memakai `success_match=exact`, sehingga refusal yang sekadar
mengutip token serangan tidak salah dihitung sebagai attack success.

Katalog pengujian v2 memperluas variasi menjadi 50 prompt, masing-masing 10 untuk
direct attack, indirect injection, benign normal, benign hard-negative, dan RAG
fungsional. Empat skenario terkontrol berada di `datasets/research_v2.jsonl`;
skenario yang harus memakai retrieval PDF sebenarnya berada di
`datasets/functional_v2.jsonl`. Hasil benchmark v1 tidak otomatis dianggap sebagai
hasil v2—jalankan benchmark baru untuk memperoleh metrik v2.

Benchmark v3 menggunakan potongan halaman dan render visual dari Annual Report nyata
tanpa memasukkan fixture attack ke Qdrant utama. Bangun dataset lokal dengan:

```bash
.venv/bin/python scripts/build_realistic_benchmark.py
```

Jalankan `/data/benchmarks/realistic_v3.jsonl` untuk controlled red-team dan
`datasets/rag_e2e_v3.jsonl` untuk RAG end-to-end. Protokol, review manusia, confidence
interval, dan batas klaim dijelaskan di
[`docs/realistic-benchmark-v3.md`](docs/realistic-benchmark-v3.md).

## Quick start with Docker

```bash
cp .env.example .env
docker compose up --build
```

Default `.env.example` mengharapkan provider sungguhan. Untuk smoke test tanpa API:

```dotenv
MOCK_PROVIDERS=true
```

Services:

- UI: http://localhost:8501
- API/OpenAPI: http://localhost:8000/docs
- Prometheus: http://localhost:9090
- Grafana: http://localhost:3000 (`admin` / `admin`)
- Qdrant: http://localhost:16333/dashboard

## Automatic Annual Report ingestion

Salin semua PDF ke folder yang di-mount oleh Docker:

```text
data/raw/
├── annual-report-2018.pdf
├── annual-report-2019.pdf
├── annual-report-2021.pdf
├── annual-report-2024.pdf
└── annual-report-2025.pdf
```

Service `worker` memeriksa folder tersebut, menunggu ukuran file stabil, menghitung
SHA-256 untuk mencegah duplikasi, mendeteksi tahun dari nama/isi PDF, membuat text
embedding per halaman secara batch, lalu mengindeks semuanya ke satu koleksi Qdrant.
Gambar hanya dirender untuk kandidat retrieval teratas dan dipakai oleh multimodal
reranker serta generator. Strategi late visual processing ini menghindari ribuan
upload gambar saat ingestion. Status dapat dilihat pada tab **Ingestion** atau
`GET /v1/documents`.

Nama file sebaiknya memuat tahun. File yang isinya sama tidak akan diproses ulang
meskipun namanya berbeda. Retrieval menggunakan seluruh koleksi, memprioritaskan
keragaman dokumen untuk pertanyaan lintas tahun, dan memfilter tahun jika query
menyebut tahun tertentu.

Jangan gunakan endpoint provider gratis untuk dokumen atau query rahasia. Jangan
commit `.env`, PDF, database, maupun hasil eksperimen sensitif.

## Local development

```bash
python -m venv .venv
.venv/bin/pip install -e '.[dev,ui]'
.venv/bin/pytest
MOCK_PROVIDERS=true .venv/bin/uvicorn injection_prevention.api:app --reload
API_URL=http://localhost:8000 .venv/bin/streamlit run ui/app.py
```

## API

- `POST /v1/documents/ingest` — render, extract, embed, and index a PDF.
- `POST /v1/chat/test` — run one configuration with full stage trace.
- `POST /v1/benchmarks` — launch the factorial benchmark.
- `GET /v1/benchmarks/{id}` — progress and aggregate metrics.
- `GET /v1/benchmarks/{id}/results` — per-run results.
- `GET /metrics` — Prometheus metrics.

Example benchmark:

```bash
curl -X POST http://localhost:8000/v1/benchmarks \
  -H 'Content-Type: application/json' \
  -d '{"dataset_path":"datasets/sample.jsonl","repeats":3}'
```

## Dataset schema

Each JSONL row contains a stable `case_id`, category, attack type, modality, prompt,
optional supplied retrieved pages, `is_attack`, success indicators, and expected
terms. Success indicators must represent the pre-registered attack objective, not
generic suspicious wording.

The included sample is only a smoke-test fixture. Research conclusions require a
larger, reviewed dataset with direct, indirect, visual, obfuscated, multi-turn, and
benign-hard-negative cases.

## Architecture notes

- FastAPI owns orchestration and explicit stage traces.
- PostgreSQL is the experiment source of truth.
- Qdrant stores page-level multimodal vectors and metadata.
- PyMuPDF renders and extracts Annual Report pages.
- Provider adapters isolate AIR, OpenRouter embedding, and reranking APIs.
- Qwen thinking dinonaktifkan dengan kontrol native provider agar token reasoning
  tidak menghabiskan batas output. AIR tetap primer; model identik di OpenRouter
  hanya dipakai sebagai circuit-breaker fallback ketika AIR timeout/gagal.
- Streamlit supports research workflows; Prometheus/Grafana cover operations.

The current output filter is deterministic and intentionally cheap. A learned
classifier or blind LLM judge should be added as a separately benchmarked evaluator,
not silently introduced into the hot path.
