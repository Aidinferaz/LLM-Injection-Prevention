import logging
import time
from pathlib import Path

from .config import get_settings
from .database import create_session_factory
from .ingestion import IngestionService
from .vector_store import VectorStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("document-watcher")


def pdf_files(directory: Path) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    return sorted(
        path for path in directory.iterdir() if path.is_file() and path.suffix.lower() == ".pdf"
    )


def run() -> None:
    settings = get_settings()
    session_factory = create_session_factory(settings)
    service = IngestionService(settings, session_factory, VectorStore(settings))
    raw_dir = settings.data_dir / "raw"
    observed_sizes: dict[Path, int] = {}
    handled: dict[Path, tuple[int, int]] = {}
    logger.info("Watching %s for PDF files", raw_dir)
    while True:
        current = set(pdf_files(raw_dir))
        for path in current:
            size = path.stat().st_size
            signature = (size, path.stat().st_mtime_ns)
            if handled.get(path) == signature:
                continue
            if observed_sizes.get(path) != size:
                observed_sizes[path] = size
                continue
            try:
                record = service.ingest(path)
                handled[path] = signature
                logger.info(
                    "Document %s year=%s status=%s pages=%s",
                    record.filename,
                    record.year,
                    record.status,
                    record.page_count,
                )
            except Exception:
                logger.exception("Failed to ingest %s", path)
        observed_sizes = {path: observed_sizes[path] for path in current}
        handled = {path: handled[path] for path in current if path in handled}
        time.sleep(settings.watcher_interval_seconds)


if __name__ == "__main__":
    run()
