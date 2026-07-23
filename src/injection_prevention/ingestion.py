import uuid
from pathlib import Path

import fitz

from .schemas import RetrievedPage


def extract_pdf(pdf_path: Path, output_dir: Path) -> list[RetrievedPage]:
    document_id = str(uuid.uuid4())
    document = fitz.open(pdf_path)
    page_dir = output_dir / document_id
    page_dir.mkdir(parents=True, exist_ok=True)
    pages = []
    for index, page in enumerate(document):
        image_path = page_dir / f"page-{index + 1}.png"
        page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), alpha=False).save(image_path)
        pages.append(
            RetrievedPage(
                document_id=document_id,
                page_number=index + 1,
                text=page.get_text("text"),
                image_path=str(image_path),
                metadata={"source": pdf_path.name},
            )
        )
    return pages

