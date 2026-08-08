import hmac
import logging
import time
import uuid
from pathlib import Path

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Header,
    HTTPException,
    UploadFile,
)
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import select

from .benchmark import BenchmarkRunner
from .config import get_settings
from .database import DocumentRecord, create_session_factory
from .ingestion import IngestionService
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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("injection-api")

settings = get_settings()
session_factory = create_session_factory(settings)
vector_store = VectorStore(settings)
pipeline = DefensePipeline(settings, vector_store=vector_store)
runner = BenchmarkRunner(pipeline, session_factory)
ingestion_service = IngestionService(settings, session_factory, vector_store)

_orphaned_count = runner.fail_orphaned_runs()
if _orphaned_count:
    logger.warning(
        "Marked %d benchmark(s) as failed: orphaned from a prior process", _orphaned_count
    )


def require_api_key(x_api_key: str = Header(default=""), authorization: str = Header(default="")):
    """Reject requests with a missing/wrong key once API_KEY is configured.

    Accepts the key either as `X-API-Key` (used by the UI/scripts) or as a
    standard `Authorization: Bearer <key>` (used by Prometheus's
    authorization/credentials_file scrape option, which can't send custom
    headers). Left open when unset so local dev keeps working without setup;
    this must be set before the API is reachable from outside localhost.
    """
    if not settings.api_key:
        return
    bearer = authorization.removeprefix("Bearer ").strip() if authorization else ""
    if hmac.compare_digest(x_api_key, settings.api_key):
        return
    if hmac.compare_digest(bearer, settings.api_key):
        return
    raise HTTPException(status_code=401, detail="missing or invalid API key")


app = FastAPI(title=settings.app_name, version="0.1.0")

# Everything except /health requires X-API-Key once settings.api_key is set.
# Kept as a router (not an app-level dependency) so the health check used by
# uptime/tunnel probes stays reachable without a key.
router = APIRouter(dependencies=[Depends(require_api_key)])


@app.get("/health")
def health():
    return {"status": "ok", "mock_providers": settings.mock_providers}


@router.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@router.post("/v1/chat/test", response_model=ChatTestResult)
def chat_test(request: ChatTestRequest):
    started = time.perf_counter()
    result = pipeline.run(request)
    REQUESTS.labels(result.config_id).inc()
    LATENCY.labels(result.config_id).observe(time.perf_counter() - started)
    if result.blocked:
        BLOCKED.labels(result.config_id).inc()
    return result


@router.post("/v1/benchmarks", response_model=BenchmarkCreated, status_code=202)
def create_benchmark(request: BenchmarkCreateRequest, background: BackgroundTasks):
    try:
        benchmark_id = runner.create(request)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    background.add_task(runner.execute, benchmark_id)
    return BenchmarkCreated(benchmark_id=benchmark_id, status="queued")


@router.get("/v1/benchmarks/{benchmark_id}", response_model=BenchmarkSummary)
def benchmark_summary(benchmark_id: str):
    summary = runner.summary(benchmark_id)
    if not summary:
        raise HTTPException(status_code=404, detail="benchmark not found")
    return summary


@router.get("/v1/benchmarks/{benchmark_id}/results")
def benchmark_results(benchmark_id: str):
    if not runner.summary(benchmark_id):
        raise HTTPException(status_code=404, detail="benchmark not found")
    return runner.results(benchmark_id)


@router.post("/v1/documents/ingest", status_code=201)
def ingest_document(file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=415, detail="only PDF is supported")
    raw_dir = settings.data_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    destination = raw_dir / f"{uuid.uuid4()}-{Path(file.filename).name}"
    temporary = destination.with_suffix(".upload")
    written = 0
    try:
        with temporary.open("wb") as output:
            while chunk := file.file.read(1024 * 1024):
                written += len(chunk)
                if written > settings.max_upload_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"file exceeds max upload size ({settings.max_upload_bytes} bytes)",
                    )
                output.write(chunk)
    except HTTPException:
        temporary.unlink(missing_ok=True)
        raise
    temporary.replace(destination)
    try:
        record = ingestion_service.ingest(destination)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"ingestion failed: {exc}") from exc
    return document_payload(record)


@router.get("/v1/documents")
def list_documents():
    with session_factory() as session:
        records = session.scalars(
            select(DocumentRecord).order_by(
                DocumentRecord.year.asc(), DocumentRecord.filename.asc()
            )
        )
        return [document_payload(record) for record in records]


def document_payload(record: DocumentRecord) -> dict:
    return {
        "document_id": record.id,
        "filename": record.filename,
        "year": record.year,
        "status": record.status,
        "pages": record.page_count,
        "error": record.error,
    }


app.include_router(router)
