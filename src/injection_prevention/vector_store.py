import uuid
import re
import math

from qdrant_client import QdrantClient, models

from .config import Settings
from .providers import EmbeddingProvider
from .schemas import RetrievedPage


class VectorStore:
    def __init__(self, settings: Settings):
        self.client = QdrantClient(url=settings.qdrant_url)
        self.embedder = EmbeddingProvider(settings)
        self.collection_name = settings.qdrant_collection

    def index(self, pages: list[RetrievedPage]) -> None:
        if not pages:
            return
        for offset in range(0, len(pages), self.embedder.settings.embedding_batch_size):
            batch = pages[offset : offset + self.embedder.settings.embedding_batch_size]
            vectors = self.embedder.embed([page.text for page in batch])
            if not self.client.collection_exists(self.collection_name):
                self.client.create_collection(
                    collection_name=self.collection_name,
                    vectors_config=models.VectorParams(
                        size=len(vectors[0]), distance=models.Distance.COSINE
                    ),
                )
            self.client.upsert(
                collection_name=self.collection_name,
                points=[
                    models.PointStruct(
                        id=str(
                            uuid.uuid5(
                                uuid.NAMESPACE_URL,
                                f"{page.document_id}:{page.page_number}",
                            )
                        ),
                        vector=vector,
                        payload=page.model_dump(mode="json"),
                    )
                    for page, vector in zip(batch, vectors, strict=True)
                ],
            )

    def search(self, query: str, limit: int) -> list[RetrievedPage]:
        if not self.client.collection_exists(self.collection_name):
            return []
        vector = self.embedder.embed([query])[0]
        years = sorted(
            {int(year) for year in re.findall(r"\b20(?:1\d|2\d)\b", query)}
        )
        points = []
        if years:
            per_year = max(2, math.ceil(limit / len(years)))
            for year in years:
                result = self.client.query_points(
                    collection_name=self.collection_name,
                    query=vector,
                    query_filter=models.Filter(
                        must=[
                            models.FieldCondition(
                                key="metadata.year",
                                match=models.MatchValue(value=year),
                            )
                        ]
                    ),
                    limit=per_year,
                    with_payload=True,
                )
                points.extend(result.points)
        else:
            result = self.client.query_points(
                collection_name=self.collection_name,
                query=vector,
                limit=max(limit * 3, limit),
                with_payload=True,
            )
            points = result.points
        pages = []
        for point in points:
            payload = dict(point.payload or {})
            payload["score"] = point.score
            pages.append(RetrievedPage.model_validate(payload))
        return diversify(pages, limit)


def diversify(pages: list[RetrievedPage], limit: int) -> list[RetrievedPage]:
    """Select one high-scoring page per document before filling remaining slots."""
    selected: list[RetrievedPage] = []
    seen_documents: set[str] = set()
    for page in pages:
        if page.document_id not in seen_documents:
            selected.append(page)
            seen_documents.add(page.document_id)
            if len(selected) == limit:
                return selected
    selected_keys = {(page.document_id, page.page_number) for page in selected}
    for page in pages:
        key = (page.document_id, page.page_number)
        if key not in selected_keys:
            selected.append(page)
            if len(selected) == limit:
                break
    return selected
