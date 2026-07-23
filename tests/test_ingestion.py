from pathlib import Path

import fitz

from injection_prevention.config import Settings
from injection_prevention.database import create_session_factory
from injection_prevention.ingestion import IngestionService, detect_year
from injection_prevention.schemas import RetrievedPage
from injection_prevention.vector_store import diversify


class FakeVectorStore:
    def __init__(self):
        self.index_calls = 0
        self.pages = []

    def index(self, pages):
        self.index_calls += 1
        self.pages.extend(pages)


def make_pdf(path: Path, text: str):
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    document.save(path)


def test_manual_pdf_is_idempotent_and_year_aware(tmp_path: Path):
    raw = tmp_path / "raw"
    raw.mkdir()
    pdf = raw / "annual-report-2024.pdf"
    make_pdf(pdf, "Annual Report 2024. Revenue increased.")
    settings = Settings(
        data_dir=tmp_path,
        mock_providers=True,
        database_url=f"sqlite:///{tmp_path / 'documents.db'}",
    )
    store = FakeVectorStore()
    service = IngestionService(settings, create_session_factory(settings), store)

    first = service.ingest(pdf)
    second = service.ingest(pdf)

    assert first.id == second.id
    assert first.year == 2024
    assert first.page_count == 1
    assert first.status == "completed"
    assert store.index_calls == 1
    assert store.pages[0].metadata["year"] == 2024


def test_detect_year_from_pdf_content(tmp_path: Path):
    pdf = tmp_path / "report.pdf"
    make_pdf(pdf, "Laporan Tahunan untuk tahun buku 2021")
    assert detect_year(pdf) == 2021


def test_retrieval_diversifies_documents():
    pages = [
        RetrievedPage(document_id="2018", page_number=1, text="a", score=0.9),
        RetrievedPage(document_id="2018", page_number=2, text="b", score=0.8),
        RetrievedPage(document_id="2019", page_number=1, text="c", score=0.7),
        RetrievedPage(document_id="2021", page_number=1, text="d", score=0.6),
    ]
    selected = diversify(pages, 3)
    assert [page.document_id for page in selected] == ["2018", "2019", "2021"]

