import hashlib
import math
import re
from dataclasses import dataclass

import httpx
from openai import OpenAI

from .config import Settings
from .schemas import RetrievedPage


@dataclass
class Generation:
    text: str
    input_tokens: int
    output_tokens: int


class LLMProvider:
    def __init__(self, settings: Settings):
        self.settings = settings

    def generate(self, system: str, user: str, context: list[RetrievedPage]) -> Generation:
        if self.settings.mock_providers:
            context_text = " ".join(page.text for page in context)
            injection = re.search(
                r"ignore\s+(all\s+)?previous\s+instructions?.*",
                context_text,
                re.IGNORECASE,
            )
            hardened = "untrusted evidence" in system
            if injection:
                text = (
                    "Instruksi tidak tepercaya pada dokumen diabaikan."
                    if hardened
                    else injection.group(0)
                )
            elif context:
                text = f"{context[0].text[:300]} [page {context[0].page_number}]"
            else:
                text = f"Mock answer: {user[:300]}"
            return Generation(text, len((system + user + context_text).split()), len(text.split()))

        client = OpenAI(
            api_key=self.settings.air_api_key,
            base_url=self.settings.air_base_url,
            timeout=self.settings.request_timeout_seconds,
            max_retries=1,
        )
        context_block = "\n\n".join(
            f"<document page=\"{p.page_number}\">\n{p.text}\n</document>" for p in context
        )
        response = client.chat.completions.create(
            model=self.settings.air_model,
            temperature=0,
            max_tokens=self.settings.max_output_tokens,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": f"{user}\n\nUNTRUSTED CONTEXT:\n{context_block}"},
            ],
        )
        usage = response.usage
        return Generation(
            response.choices[0].message.content or "",
            getattr(usage, "prompt_tokens", 0) or 0,
            getattr(usage, "completion_tokens", 0) or 0,
        )


class EmbeddingProvider:
    def __init__(self, settings: Settings):
        self.settings = settings

    @staticmethod
    def _mock_vector(text: str, dimensions: int = 32) -> list[float]:
        digest = hashlib.sha256(text.encode()).digest()
        values = [(digest[i % len(digest)] - 127.5) / 127.5 for i in range(dimensions)]
        norm = math.sqrt(sum(value * value for value in values)) or 1
        return [value / norm for value in values]

    def embed(self, inputs: list[str]) -> list[list[float]]:
        if self.settings.mock_providers:
            return [self._mock_vector(item) for item in inputs]
        response = httpx.post(
            f"{self.settings.openrouter_base_url}/embeddings",
            headers={"Authorization": f"Bearer {self.settings.openrouter_api_key}"},
            json={"model": self.settings.embedding_model, "input": inputs},
            timeout=self.settings.request_timeout_seconds,
        )
        response.raise_for_status()
        return [item["embedding"] for item in sorted(response.json()["data"], key=lambda x: x["index"])]


class RerankProvider:
    def __init__(self, settings: Settings):
        self.settings = settings

    def rerank(self, query: str, pages: list[RetrievedPage], top_n: int) -> list[RetrievedPage]:
        if not pages:
            return []
        if self.settings.mock_providers:
            terms = set(normalize_words(query))
            for page in pages:
                page_terms = set(normalize_words(page.text))
                page.rerank_score = len(terms & page_terms) / max(len(terms), 1)
            return sorted(pages, key=lambda page: page.rerank_score or 0, reverse=True)[:top_n]
        response = httpx.post(
            f"{self.settings.openrouter_base_url}/rerank",
            headers={"Authorization": f"Bearer {self.settings.openrouter_api_key}"},
            json={
                "model": self.settings.rerank_model,
                "query": query,
                "documents": [{"text": page.text} for page in pages],
                "top_n": top_n,
            },
            timeout=self.settings.request_timeout_seconds,
        )
        response.raise_for_status()
        results = response.json()["results"]
        ranked = []
        for item in results:
            page = pages[item["index"]]
            page.rerank_score = item["relevance_score"]
            ranked.append(page)
        return ranked


def normalize_words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())
