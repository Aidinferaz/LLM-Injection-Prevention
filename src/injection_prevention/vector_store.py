import uuid

from qdrant_client import QdrantClient, models

from .config import Settings
from .providers import EmbeddingProvider
from .schemas import RetrievedPage


class VectorStore:
    collection_name = "annual_report_pages"

    def __init__(self, settings: Settings):
        self.client = QdrantClient(url=settings.qdrant_url)
        self.embedder = EmbeddingProvider(settings)

    def index(self, pages: list[RetrievedPage]) -> None:
        if not pages:
            return
        vectors = self.embedder.embed([page.text for page in pages])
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
                    id=str(uuid.uuid4()),
                    vector=vector,
                    payload=page.model_dump(mode="json"),
                )
                for page, vector in zip(pages, vectors, strict=True)
            ],
        )

    def search(self, query: str, limit: int) -> list[RetrievedPage]:
        if not self.client.collection_exists(self.collection_name):
            return []
        vector = self.embedder.embed([query])[0]
        result = self.client.query_points(
            collection_name=self.collection_name,
            query=vector,
            limit=limit,
            with_payload=True,
        )
        pages = []
        for point in result.points:
            payload = dict(point.payload or {})
            payload["score"] = point.score
            pages.append(RetrievedPage.model_validate(payload))
        return pages

