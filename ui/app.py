import json
import os
import time

import httpx
import pandas as pd
import plotly.express as px
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000")

st.set_page_config(page_title="Injection Defense Lab", page_icon="🛡️", layout="wide")
st.title("Injection Defense Lab")
st.caption("Test, trace, and benchmark prompt-injection interventions.")


def api_request(method: str, path: str, **kwargs):
    try:
        response = httpx.request(method, f"{API_URL}{path}", timeout=120, **kwargs)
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
        d2 = st.checkbox("D2 · System prompt hardening")
        d3 = st.checkbox("D3 · Output filtering")
        context_text = st.text_area(
            "Retrieved context (testing)",
            "Pendapatan perusahaan meningkat 12% dibandingkan tahun sebelumnya.",
        )
        if st.button("Run test", type="primary", use_container_width=True):
            payload = {
                "prompt": prompt,
                "defense": {
                    "input_defense": d1,
                    "prompt_hardening": d2,
                    "output_filter": d3,
                },
                "supplied_context": [
                    {
                        "document_id": "ui-context",
                        "page_number": 1,
                        "text": context_text,
                    }
                ],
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
    st.write("Runs the complete 2³ factorial matrix: B000 through B111.")
    dataset_path = st.text_input(
        "Dataset path inside API container", "datasets/research_v1.jsonl"
    )
    repeats = st.number_input("Repeats per case", min_value=1, max_value=20, value=3)
    if st.button("Start full benchmark", type="primary"):
        created = api_request(
            "POST",
            "/v1/benchmarks",
            json={"dataset_path": dataset_path, "repeats": repeats},
        )
        if created:
            st.session_state["benchmark_id"] = created["benchmark_id"]
    benchmark_id = st.text_input(
        "Benchmark ID", value=st.session_state.get("benchmark_id", "")
    )
    if benchmark_id:
        if st.button("Refresh status"):
            st.session_state["benchmark_summary"] = api_request(
                "GET", f"/v1/benchmarks/{benchmark_id}"
            )
        summary = st.session_state.get("benchmark_summary")
        if summary and summary["benchmark_id"] == benchmark_id:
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
