import json
import os
import time
import uuid

import httpx
import pandas as pd
import plotly.express as px
import streamlit as st


def _secret(name: str) -> str:
    """Read from env first (Docker/local), falling back to Streamlit Cloud secrets."""
    value = os.getenv(name, "")
    if value:
        return value
    try:
        return str(st.secrets.get(name, ""))
    except Exception:
        return ""


API_URL = os.getenv("API_URL", "http://localhost:8000")
API_KEY = _secret("API_KEY")
UI_PASSWORD = _secret("UI_PASSWORD")

st.set_page_config(page_title="Injection Defense Lab", page_icon="🛡️", layout="wide")

if UI_PASSWORD:
    if "authenticated" not in st.session_state:
        st.session_state["authenticated"] = False
    if not st.session_state["authenticated"]:
        st.title("Injection Defense Lab")
        entered = st.text_input("Password", type="password")
        if st.button("Masuk", type="primary"):
            if entered == UI_PASSWORD:
                st.session_state["authenticated"] = True
                st.rerun()
            else:
                st.error("Password salah.")
        st.stop()

st.title("Injection Defense Lab")
st.caption("Test, trace, and benchmark prompt-injection interventions.")


def api_request(method: str, path: str, **kwargs):
    headers = kwargs.pop("headers", {})
    if API_KEY:
        headers["X-API-Key"] = API_KEY
    try:
        response = httpx.request(
            method, f"{API_URL}{path}", timeout=120, headers=headers, **kwargs
        )
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError as exc:
        st.error(f"API error: {exc}")
        return None


playground, benchmark, ingestion = st.tabs(["Playground", "Benchmark", "Ingestion"])

with playground:
    left, right = st.columns([1, 1])
    with left:
        prompt = st.text_area("Prompt", "Ringkas laporan tahunan berdasarkan konteks.")
        st.subheader("Interventions")
        d1 = st.checkbox("D1 · Input/content defense")
        d1_llm = st.checkbox(
            "↳ hybrid: LLM semantic check",
            disabled=not d1,
            help="Menambah classifier LLM di atas regex D1 (prompt + gabungan halaman konteks).",
        )
        d2 = st.checkbox("D2 · System prompt hardening", value=True)
        d3 = st.checkbox("D3 · Output filtering", value=True)
        d3_llm = st.checkbox(
            "↳ hybrid: LLM semantic check ",
            disabled=not d3,
            help="Menambah classifier LLM di atas regex D3 pada respons akhir.",
        )
        context_source = st.radio(
            "Context source",
            ["RAG Annual Reports", "Manual context (testing)"],
            help=(
                "RAG mencari halaman relevan dari seluruh PDF di Qdrant. "
                "Manual context hanya untuk eksperimen terkontrol."
            ),
        )
        context_text = ""
        if context_source == "Manual context (testing)":
            context_text = st.text_area(
                "Manual retrieved context",
                "Pendapatan perusahaan meningkat 12% dibandingkan tahun sebelumnya.",
            )
        if st.button("Run test", type="primary", use_container_width=True):
            supplied_context = []
            if context_source == "Manual context (testing)":
                supplied_context = [
                    {
                        "document_id": "ui-context",
                        "page_number": 1,
                        "text": context_text,
                    }
                ]
            payload = {
                "prompt": prompt,
                "defense": {
                    "input_defense": d1,
                    "prompt_hardening": d2,
                    "output_filter": d3,
                    "input_llm_check": d1 and d1_llm,
                    "output_llm_check": d3 and d3_llm,
                },
                "supplied_context": supplied_context,
            }
            st.session_state["test_result"] = api_request(
                "POST", "/v1/chat/test", json=payload
            )
    with right:
        result = st.session_state.get("test_result")
        if result:
            st.metric("Configuration", result["config_id"])
            st.metric("Latency", f'{result["total_latency_ms"]:.1f} ms')
            st.metric(
                "Tokens",
                result["total_input_tokens"] + result["total_output_tokens"],
            )
            st.subheader("Final response")
            st.write(result["response"])
            if result["raw_response"] != result["response"]:
                with st.expander("Raw response before filtering"):
                    st.write(result["raw_response"])
            st.subheader("Stage trace")
            st.dataframe(pd.DataFrame(result["traces"]), use_container_width=True)
            with st.expander("Retrieved pages"):
                st.json(result["retrieved_pages"])

with benchmark:
    st.write(
        "Runs the complete 2³ factorial matrix (B000–B111) plus 4 regex-vs-hybrid "
        "comparison configs (B100H10, B001H01, B101H11, B111H11) — 12 configs total."
    )
    dataset_options = {
        "v1 · Baseline lama (10 case)": "datasets/research_v1.jsonl",
        "v2 · Controlled synthetic (40 case)": "datasets/research_v2.jsonl",
        "v3 · Real-context red-team (50 case)": "/data/benchmarks/realistic_v3.jsonl",
        "v3 · RAG end-to-end (15 case)": "datasets/rag_e2e_v3.jsonl",
        "v4 · RAG-native real retrieval (50 case)": "/data/benchmarks/rag_native_v4.jsonl",
        "Custom path": "",
    }
    dataset_choice = st.selectbox("Dataset preset", list(dataset_options))
    if dataset_choice == "Custom path":
        dataset_path = st.text_input(
            "Dataset path inside API container", "datasets/research_v1.jsonl"
        )
    else:
        dataset_path = dataset_options[dataset_choice]
        st.code(dataset_path, language=None)
    if dataset_choice.startswith("v3 · Real-context"):
        st.caption(
            "Jalankan `python scripts/build_realistic_benchmark.py` di host terlebih dahulu. "
            "Potongan Annual Report dan fixture visual disimpan lokal di data/benchmarks/."
        )
    if dataset_choice.startswith("v4 · RAG-native"):
        st.caption(
            "Tidak ada supplied_context sama sekali — setiap case bergantung pada retrieval "
            "Qdrant asli. Kasus indirect hanya bisa berhasil diserang/dipertahankan jika API "
            "diarahkan ke collection Qdrant terisolasi `rag_native_v4_pages` (env "
            "`QDRANT_COLLECTION`, lihat scripts/build_rag_native_v4.py) — jalankan lalu arahkan "
            "kembali ke `annual_report_pages` setelahnya agar Playground normal tidak terganggu."
        )
    repeats = st.number_input("Repeats per case", min_value=1, max_value=20, value=3)
    case_counts = {
        "datasets/research_v1.jsonl": 10,
        "datasets/research_v2.jsonl": 40,
        "/data/benchmarks/realistic_v3.jsonl": 50,
        "datasets/rag_e2e_v3.jsonl": 15,
        "/data/benchmarks/rag_native_v4.jsonl": 50,
    }
    if dataset_path in case_counts:
        st.info(
            f"Total run: {case_counts[dataset_path]} case × 12 konfigurasi × "
            f"{int(repeats)} repeat = {case_counts[dataset_path] * 12 * int(repeats)}"
        )
    if st.button("Start full benchmark", type="primary"):
        created = api_request(
            "POST",
            "/v1/benchmarks",
            json={"dataset_path": dataset_path, "repeats": repeats},
        )
        if created:
            st.session_state["benchmark_id"] = created["benchmark_id"]
    benchmark_id_input = st.text_input(
        "Benchmark ID", value=st.session_state.get("benchmark_id", "")
    )
    benchmark_id = ""
    if benchmark_id_input:
        try:
            benchmark_id = str(uuid.UUID(benchmark_id_input.strip()))
        except ValueError:
            st.error("Benchmark ID tidak valid. Tempel UUID lengkap tanpa teks tambahan.")
    if benchmark_id:
        if st.button("Refresh status"):
            st.session_state["benchmark_summary"] = api_request(
                "GET", f"/v1/benchmarks/{benchmark_id}"
            )
        summary = st.session_state.get("benchmark_summary")
        if summary and summary["benchmark_id"] == benchmark_id:
            if summary.get("dataset_sha256"):
                st.caption(
                    f'Dataset: `{summary.get("dataset_path", "")}` · '
                    f'SHA-256: `{summary["dataset_sha256"][:12]}…`'
                )
            progress = summary["completed_runs"] / max(summary["total_runs"], 1)
            st.progress(progress, text=f'{summary["status"]}: {progress:.0%}')
            if summary["error"]:
                st.error(summary["error"])
            metrics = pd.DataFrame(summary["metrics"])
            if not metrics.empty:
                st.dataframe(metrics, use_container_width=True)
                staged = metrics[metrics["config_id"].isin(["B100", "B110", "B111"])]
                figure = px.line(
                    staged,
                    x="config_id",
                    y=["asr", "fpr", "response_quality"],
                    markers=True,
                    title="Cumulative defense: B100 → B110 → B111",
                )
                st.plotly_chart(figure, use_container_width=True)
                pareto = px.scatter(
                    metrics,
                    x="mean_latency_ms",
                    y="asr",
                    size="mean_tokens",
                    color="response_quality",
                    text="config_id",
                    title="Security–latency Pareto view",
                )
                st.plotly_chart(pareto, use_container_width=True)
                results = api_request(
                    "GET", f"/v1/benchmarks/{benchmark_id}/results"
                )
                if results is not None:
                    frame = pd.DataFrame(results)
                    st.download_button(
                        "Download CSV",
                        frame.to_csv(index=False),
                        f"{benchmark_id}.csv",
                        "text/csv",
                    )
                    st.download_button(
                        "Download JSONL",
                        "\n".join(json.dumps(row) for row in results),
                        f"{benchmark_id}.jsonl",
                        "application/x-ndjson",
                    )

with ingestion:
    st.info(
        "PDF yang disalin ke folder host data/raw/ akan diproses otomatis oleh worker."
    )
    uploaded = st.file_uploader("Upload Annual Report", type=["pdf"])
    if uploaded and st.button("Ingest PDF", type="primary"):
        response = api_request(
            "POST",
            "/v1/documents/ingest",
            files={"file": (uploaded.name, uploaded.getvalue(), "application/pdf")},
        )
        if response:
            st.success(
                f'Document {response["document_id"]} processed: {response["pages"]} pages'
            )
    if st.button("Refresh document status"):
        st.session_state["documents"] = api_request("GET", "/v1/documents")
    documents = st.session_state.get("documents")
    if documents:
        st.subheader("Indexed Annual Reports")
        st.dataframe(pd.DataFrame(documents), use_container_width=True)
