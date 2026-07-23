from pathlib import Path

import fitz

from .schemas import RetrievedPage


def hydrate_page_images(pages: list[RetrievedPage], data_dir: Path) -> list[RetrievedPage]:
    """Render only retrieved candidates, avoiding image processing for the whole corpus."""
    documents: dict[str, fitz.Document] = {}
    try:
        for page in pages:
            if page.image_path and Path(page.image_path).exists():
                continue
            source_path = page.metadata.get("source_path")
            if not source_path:
                continue
            path = Path(source_path)
            if not path.exists():
                continue
            document = documents.setdefault(str(path), fitz.open(path))
            output_dir = data_dir / "processed" / page.document_id / "candidates"
            output_dir.mkdir(parents=True, exist_ok=True)
            output_path = output_dir / f"page-{page.page_number}.jpg"
            if not output_path.exists():
                source_page = document.load_page(page.page_number - 1)
                source_page.get_pixmap(matrix=fitz.Matrix(1, 1), alpha=False).save(
                    output_path,
                    jpg_quality=70,
                )
            page.image_path = str(output_path)
        return pages
    finally:
        for document in documents.values():
            document.close()
