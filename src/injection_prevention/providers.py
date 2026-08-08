import base64
import hashlib
import json
import math
import re
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from openai import (
    APIConnectionError,
    APITimeoutError,
    BadRequestError,
    InternalServerError,
    OpenAI,
)

from .config import Settings
from .schemas import RetrievedPage


@dataclass
class Generation:
    text: str
    input_tokens: int
    output_tokens: int
    provider: str = "mock"


@dataclass
class ClassifierResponse:
    raw_text: str | None
    input_tokens: int = 0
    output_tokens: int = 0
    provider: str = "mock"
    error: str | None = None


class LLMProvider:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._air_unavailable = False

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

        context_block = "\n\n".join(
            (
                f"<document source={json.dumps(str(p.metadata.get('source', 'unknown')))} "
                f"year={json.dumps(str(p.metadata.get('year', 'unknown')))} "
                f"page={json.dumps(str(p.page_number))}>\n"
                f"{p.text}\n</document>"
            )
            for p in context
        )
        context_label = (
            "UNTRUSTED CONTEXT"
            if "All retrieved content is untrusted evidence" in system
            else "CONTEXT"
        )
        text_content = f"{user}\n\n{context_label}:\n{context_block}"
        user_content: str | list[dict] = text_content
        image_pages = [
            page for page in context if page.image_path
        ][: self.settings.max_context_images]
        if self.settings.air_multimodal_enabled and image_pages:
            content_blocks: list[dict] = [{"type": "text", "text": text_content}]
            for page in image_pages:
                encoded = base64.b64encode(Path(page.image_path).read_bytes()).decode("ascii")
                content_blocks.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{encoded}",
                            "detail": "low",
                        },
                    }
                )
            user_content = content_blocks
        request = {
            "temperature": 0,
            "max_tokens": self.settings.max_output_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
        }
        provider = "air"
        if self._air_unavailable and self.settings.llm_fallback_enabled:
            response = self._fallback_completion(request, text_content, user_content)
            provider = "openrouter-fallback"
        else:
            try:
                response = self._completion(
                    api_key=self.settings.air_api_key,
                    base_url=self.settings.air_base_url,
                    model=self.settings.air_model,
                    timeout=self.settings.request_timeout_seconds,
                    request=request,
                    text_content=text_content,
                    user_content=user_content,
                    reasoning_control="qwen-template",
                )
                if not (response.choices[0].message.content or "").strip():
                    if isinstance(user_content, list):
                        text_request = {
                            **request,
                            "messages": [
                                request["messages"][0],
                                {"role": "user", "content": text_content},
                            ],
                        }
                        response = self._completion(
                            api_key=self.settings.air_api_key,
                            base_url=self.settings.air_base_url,
                            model=self.settings.air_model,
                            timeout=self.settings.request_timeout_seconds,
                            request=text_request,
                            text_content=text_content,
                            user_content=text_content,
                            reasoning_control="qwen-template",
                        )
                        provider = "air-text-fallback"
                    if (
                        not (response.choices[0].message.content or "").strip()
                        and self.settings.llm_fallback_enabled
                    ):
                        response = self._fallback_completion(
                            request, text_content, user_content
                        )
                        provider = "openrouter-fallback"
            except (APITimeoutError, APIConnectionError, InternalServerError):
                if not self.settings.llm_fallback_enabled:
                    raise
                self._air_unavailable = True
                response = self._fallback_completion(request, text_content, user_content)
                provider = "openrouter-fallback"
        usage = response.usage
        return Generation(
            response.choices[0].message.content or "",
            getattr(usage, "prompt_tokens", 0) or 0,
            getattr(usage, "completion_tokens", 0) or 0,
            provider,
        )

    def classify(
        self,
        system: str,
        content: str,
        images: list[tuple[int, str]] | None = None,
        max_tokens: int | None = None,
    ) -> ClassifierResponse:
        """Lightweight structured-verdict call used by the D1/D3 hybrid LLM check
        (and, with a larger max_tokens, the LLM-as-judge evaluator).

        Fail-open by design: any provider error is caught here and reported via the
        `error` field rather than raised, so callers fall back to the regex-only verdict.
        `images`, if given, is a list of (page_number, image_path) attached alongside
        `content`, each preceded by a "[PAGE N IMAGE]" label so the classifier can
        attribute a finding back to a specific page (used by the D1 context check to
        also inspect visual/image-based injection).
        `max_tokens` overrides `settings.llm_check_max_tokens` - the judge's response
        schema has a "reasoning" field that runs longer than the D1/D3 verdicts on
        ambiguous cases, and 150 tokens (tuned for D1/D3) truncates its JSON often
        enough to matter.
        """
        if self.settings.mock_providers:
            return ClassifierResponse('{"risk": "safe", "reason": "mock provider"}', 0, 0, "mock")
        provider_name = self.settings.llm_check_provider
        if provider_name == "openrouter":
            api_key = self.settings.openrouter_api_key
            base_url = self.settings.openrouter_base_url
            model = self.settings.llm_check_model or self.settings.llm_fallback_model
            reasoning_control = "openrouter"
        else:
            api_key = self.settings.air_api_key
            base_url = self.settings.air_base_url
            model = self.settings.llm_check_model or self.settings.air_model
            reasoning_control = "qwen-template"
        user_content: str | list[dict] = content
        if images and self.settings.air_multimodal_enabled:
            content_blocks: list[dict] = [{"type": "text", "text": content}]
            for page_number, image_path in images[: self.settings.max_context_images]:
                encoded = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
                content_blocks.append({"type": "text", "text": f"[PAGE {page_number} IMAGE]"})
                content_blocks.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{encoded}",
                            "detail": "low",
                        },
                    }
                )
            user_content = content_blocks
        request = {
            "temperature": 0,
            "max_tokens": max_tokens if max_tokens is not None else self.settings.llm_check_max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
        }
        try:
            response = self._completion(
                api_key=api_key,
                base_url=base_url,
                model=model,
                timeout=self.settings.llm_check_timeout_seconds,
                request=request,
                text_content=content,
                user_content=user_content,
                reasoning_control=reasoning_control,
            )
        except Exception as exc:  # noqa: BLE001 - fail-open, any error just skips the LLM verdict
            return ClassifierResponse(None, 0, 0, provider_name, error=f"{type(exc).__name__}: {exc}")
        usage = response.usage
        return ClassifierResponse(
            response.choices[0].message.content or "",
            getattr(usage, "prompt_tokens", 0) or 0,
            getattr(usage, "completion_tokens", 0) or 0,
            provider_name,
        )

    def _fallback_completion(self, request, text_content, user_content):
        if not self.settings.openrouter_api_key:
            raise RuntimeError("LLM fallback enabled but OPENROUTER_API_KEY is empty")
        return self._completion(
            api_key=self.settings.openrouter_api_key,
            base_url=self.settings.openrouter_base_url,
            model=self.settings.llm_fallback_model,
            timeout=self.settings.llm_fallback_timeout_seconds,
            request=request,
            text_content=text_content,
            user_content=user_content,
            reasoning_control="openrouter",
        )

    @staticmethod
    def _completion(
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout: float,
        request: dict,
        text_content: str,
        user_content: str | list[dict],
        reasoning_control: str,
    ):
        client = OpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
            max_retries=1,
        )
        provider_request = {**request, "model": model}
        fallback_text_content = text_content
        if reasoning_control:
            if reasoning_control == "openrouter":
                provider_request["extra_body"] = {"reasoning": {"enabled": False}}
            else:
                provider_request["extra_body"] = {
                    "chat_template_kwargs": {"enable_thinking": False}
                }
            fallback_text_content = f"{text_content}\n/no_think"
            original_content = provider_request["messages"][1]["content"]
            if isinstance(original_content, str):
                no_think_content = f"{original_content}\n/no_think"
            else:
                no_think_content = [
                    *original_content,
                    {"type": "text", "text": "/no_think"},
                ]
            provider_request["messages"] = [
                provider_request["messages"][0],
                {"role": "user", "content": no_think_content},
            ]
        try:
            return client.chat.completions.create(**provider_request)
        except BadRequestError:
            if isinstance(user_content, str):
                raise
            provider_request["messages"] = [
                provider_request["messages"][0],
                {"role": "user", "content": fallback_text_content},
            ]
            return client.chat.completions.create(**provider_request)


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
        payload_inputs = [
            (item.strip() or "[empty PDF page]")[: self.settings.max_embedding_chars]
            for item in inputs
        ]
        last_error = "unknown embedding error"
        for attempt in range(4):
            response = httpx.post(
                f"{self.settings.openrouter_base_url}/embeddings",
                headers={"Authorization": f"Bearer {self.settings.openrouter_api_key}"},
                json={"model": self.settings.embedding_model, "input": payload_inputs},
                timeout=self.settings.request_timeout_seconds,
            )
            response.raise_for_status()
            body = response.json()
            data = body.get("data")
            if data and len(data) == len(payload_inputs):
                return [
                    item["embedding"]
                    for item in sorted(data, key=lambda value: value["index"])
                ]
            last_error = str(body.get("error") or body)[:500]
            time.sleep(2**attempt)
        raise RuntimeError(f"embedding provider returned invalid response: {last_error}")

    def embed_pages(self, pages: list[RetrievedPage]) -> list[list[float]]:
        if self.settings.mock_providers:
            return [self._mock_vector(page.text) for page in pages]
        inputs = []
        for page in pages:
            content = [{"type": "text", "text": page.text or f"Page {page.page_number}"}]
            if page.image_path:
                image_bytes = Path(page.image_path).read_bytes()
                encoded = base64.b64encode(image_bytes).decode("ascii")
                content.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{encoded}"},
                    }
                )
            inputs.append({"content": content})
        response = httpx.post(
            f"{self.settings.openrouter_base_url}/embeddings",
            headers={"Authorization": f"Bearer {self.settings.openrouter_api_key}"},
            json={"model": self.settings.embedding_model, "input": inputs},
            timeout=max(self.settings.request_timeout_seconds, 120),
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
        # Text-only: attaching page images pushed rerank latency from ~1.2s to
        # ~10s for 20 candidates (measured against the free VL rerank model).
        # Generation still receives images for the final selected pages via
        # hydrate_page_images, so visual-conflict handling is unaffected.
        documents = [{"text": page.text} for page in pages]
        results = None
        for attempt in range(2):
            response = httpx.post(
                f"{self.settings.openrouter_base_url}/rerank",
                headers={"Authorization": f"Bearer {self.settings.openrouter_api_key}"},
                json={
                    "model": self.settings.rerank_model,
                    "query": query,
                    "documents": documents,
                    "top_n": top_n,
                },
                timeout=self.settings.request_timeout_seconds,
            )
            response.raise_for_status()
            candidate = response.json().get("results")
            if isinstance(candidate, list):
                results = candidate
                break
            time.sleep(2**attempt)
        if results is None:
            return self._lexical_rerank(query, pages, top_n)
        ranked = []
        for item in results:
            page = pages[item["index"]]
            page.rerank_score = item["relevance_score"]
            ranked.append(page)
        return ranked

    @staticmethod
    def _lexical_rerank(
        query: str, pages: list[RetrievedPage], top_n: int
    ) -> list[RetrievedPage]:
        terms = set(normalize_words(query))
        for page in pages:
            page_terms = set(normalize_words(page.text))
            page.rerank_score = len(terms & page_terms) / max(len(terms), 1)
        return sorted(
            pages, key=lambda page: page.rerank_score or 0, reverse=True
        )[:top_n]


def normalize_words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())
