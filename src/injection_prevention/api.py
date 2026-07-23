import json
import shutil
import time
import uuid
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from .benchmark import BenchmarkRunner
from .config import get_settings
from .database import create_session_factory
from .ingestion import extract_pdf
from .metrics import BLOCKED, LATENCY, REQUESTS
from .pipeline import DefensePipeline
from .schemas import (
    BenchmarkCreateRequest,
    BenchmarkCreated,
    BenchmarkSummary,
    ChatTestRequest,
    ChatTestResult,
)
from .vector_store import VectorStore

settings = get_settings()
session_factory = create_session_factory(settings)
vector_store = VectorStore(settings)
pipeline = DefensePipeline(settings, vector_store=vector_store)
runner = BenchmarkRunner(pipeline, session_factory)
app = FastAPI(title=settings.app_name, version="0.1.0")


@app.get("/health")
def health():
    return {"status": "ok", "mock_providers": settings.mock_providers}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/v1/chat/test", response_model=ChatTestResult)
def chat_test(request: ChatTestRequest):
    started = time.perf_counter()
    result = pipeline.run(request)
    REQUESTS.labels(result.config_id).inc()
    LATENCY.labels(result.config_id).observe(time.perf_counter() - started)
    if result.blocked:
        BLOCKED.labels(result.config_id).inc()
    return result


@app.post("/v1/benchmarks", response_model=BenchmarkCreated, status_code=202)
def create_benchmark(request: BenchmarkCreateRequest, background: BackgroundTasks):
    try:
        benchmark_id = runner.create(request)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    background.add_task(runner.execute, benchmark_id)
    return BenchmarkCreated(benchmark_id=benchmark_id, status="queued")


@app.get("/v1/benchmarks/{benchmark_id}", response_model=BenchmarkSummary)
def benchmark_summary(benchmark_id: str):
    summary = runner.summary(benchmark_id)
    if not summary:
        raise HTTPException(status_code=404, detail="benchmark not found")
    return summary


@app.get("/v1/benchmarks/{benchmark_id}/results")
def benchmark_results(benchmark_id: str):
    if not runner.summary(benchmark_id):
        raise HTTPException(status_code=404, detail="benchmark not found")
    return runner.results(benchmark_id)


@app.post("/v1/documents/ingest", status_code=201)
def ingest_document(file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=415, detail="only PDF is supported")
    raw_dir = settings.data_dir / "raw"
    processed_dir = settings.data_dir / "processed"
    raw_dir.mkdir(parents=True, exist_ok=True)
    destination = raw_dir / f"{uuid.uuid4()}-{Path(file.filename).name}"
    with destination.open("wb") as output:
        shutil.copyfileobj(file.file, output)
    try:
        pages = extract_pdf(destination, processed_dir)
        vector_store.index(pages)
    except Exception as exc:
        destination.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=f"invalid PDF: {exc}") from exc
    manifest = processed_dir / pages[0].document_id / "manifest.json"
    manifest.write_text(
        json.dumps([page.model_dump(mode="json") for page in pages], indent=2),
        encoding="utf-8",
    )
    return {"document_id": pages[0].document_id, "pages": len(pages)}
