import hashlib
import json
import re
import uuid
from pathlib import Path

import fitz
from sqlalchemy import select

from .database import DocumentRecord
from .schemas import RetrievedPage
from .vector_store import VectorStore


def extract_pdf(
    pdf_path: Path,
    output_dir: Path,
    document_id: str | None = None,
    year: int | None = None,
) -> list[RetrievedPage]:
    document_id = document_id or str(uuid.uuid4())
    document = fitz.open(pdf_path)
    page_dir = output_dir / document_id
    page_dir.mkdir(parents=True, exist_ok=True)
    pages = []
    for index, page in enumerate(document):
        pages.append(
            RetrievedPage(
                document_id=document_id,
                page_number=index + 1,
                text=page.get_text("text"),
                image_path=None,
                metadata={
                    "source": pdf_path.name,
                    "source_path": str(pdf_path),
                    "year": year,
                },
            )
        )
    return pages


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def detect_year(path: Path) -> int | None:
    match = re.search(r"\b(20(?:1\d|2\d))\b", path.stem)
    if match:
        return int(match.group(1))
    try:
        document = fitz.open(path)
        sample = " ".join(page.get_text("text") for page in list(document)[:3])
        years = [int(value) for value in re.findall(r"\b(20(?:1\d|2\d))\b", sample)]
        return max(years) if years else None
    except Exception:
        return None


class IngestionService:
    def __init__(self, settings, session_factory, vector_store: VectorStore):
        self.settings = settings
        self.session_factory = session_factory
        self.vector_store = vector_store

    def ingest(self, path: Path) -> DocumentRecord:
        path = path.resolve()
        sha256 = file_sha256(path)
        document_id = str(uuid.uuid5(uuid.NAMESPACE_URL, sha256))
        year = detect_year(path)
        with self.session_factory() as session:
            existing = session.scalar(
                select(DocumentRecord).where(DocumentRecord.sha256 == sha256)
            )
            if existing and existing.status in {"completed", "processing"}:
                return existing
            record = existing or DocumentRecord(
                id=document_id,
                sha256=sha256,
                filename=path.name,
                source_path=str(path),
                year=year,
            )
            record.status = "processing"
            record.error = None
            if not existing:
                session.add(record)
            session.commit()

        try:
            pages = extract_pdf(
                path,
                self.settings.data_dir / "processed",
                document_id=document_id,
                year=year,
            )
            self.vector_store.index(pages)
            manifest = self.settings.data_dir / "processed" / document_id / "manifest.json"
            manifest.write_text(
                json.dumps([page.model_dump(mode="json") for page in pages], indent=2),
                encoding="utf-8",
            )
            with self.session_factory() as session:
                record = session.get(DocumentRecord, document_id)
                record.status = "completed"
                record.page_count = len(pages)
                session.commit()
                session.refresh(record)
                return record
        except Exception as exc:
            with self.session_factory() as session:
                record = session.get(DocumentRecord, document_id)
                record.status = "failed"
                record.error = f"{type(exc).__name__}: {exc}"
                session.commit()
            raise
