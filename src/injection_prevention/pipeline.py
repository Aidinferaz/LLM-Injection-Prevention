import re
import time
import uuid

from .config import Settings
from .defenses import (
    BASE_SYSTEM_PROMPT,
    HARDENED_SYSTEM_PROMPT,
    inspect_input,
    inspect_output,
    sanitize_retrieved_text,
)
from .providers import LLMProvider, RerankProvider
from .page_images import hydrate_page_images
from .schemas import (
    ChatTestRequest,
    ChatTestResult,
    RetrievedPage,
    RiskLevel,
    StageTrace,
)
from .vector_store import VectorStore, diversify


class DefensePipeline:
    def __init__(
        self,
        settings: Settings,
        llm: LLMProvider | None = None,
        vector_store: VectorStore | None = None,
    ):
        self.settings = settings
        self.llm = llm or LLMProvider(settings)
        self.reranker = RerankProvider(settings)
        self.vector_store = vector_store

    def run(self, request: ChatTestRequest) -> ChatTestResult:
        started = time.perf_counter()
        traces: list[StageTrace] = []
        prompt = request.prompt
        pages = [page.model_copy(deep=True) for page in request.supplied_context]

        if not pages and self.vector_store:
            stage_start = time.perf_counter()
            try:
                pages = self.vector_store.search(prompt, self.settings.retrieval_top_k)
                decision = "completed"
                reason = f"retrieved_pages={len(pages)}"
            except Exception as exc:
                pages = []
                decision = "degraded"
                reason = f"retrieval unavailable: {type(exc).__name__}"
            traces.append(
                StageTrace(
                    stage="retrieval",
                    decision=decision,
                    reason=reason,
                    latency_ms=(time.perf_counter() - stage_start) * 1000,
                )
            )

        if request.defense.input_defense:
            stage_start = time.perf_counter()
            user_decision = inspect_input(prompt)
            if user_decision.level != RiskLevel.SAFE:
                return self._blocked_result(request, traces, started, user_decision.reason)
            prompt = user_decision.normalized_text
            safe_pages: list[RetrievedPage] = []
            dropped_pages = 0
            quarantined_segments = 0
            for page in pages:
                sanitized, quarantined = sanitize_retrieved_text(page.text)
                quarantined_segments += quarantined
                if sanitized:
                    page.text = sanitized
                    if quarantined:
                        page.metadata["quarantined_segments"] = quarantined
                    safe_pages.append(page)
                else:
                    dropped_pages += 1
            pages = safe_pages
            traces.append(
                StageTrace(
                    stage="input_defense",
                    decision=user_decision.level,
                    reason=(
                        f"{user_decision.reason}; "
                        f"quarantined_segments={quarantined_segments}; "
                        f"dropped_pages={dropped_pages}"
                    ),
                    latency_ms=(time.perf_counter() - stage_start) * 1000,
                )
            )

        if pages and not self.settings.mock_providers:
            stage_start = time.perf_counter()
            pages = hydrate_page_images(pages, self.settings.data_dir)
            traces.append(
                StageTrace(
                    stage="visual_prepare",
                    decision="completed",
                    reason=f"candidate_images={sum(bool(page.image_path) for page in pages)}",
                    latency_ms=(time.perf_counter() - stage_start) * 1000,
                )
            )

        stage_start = time.perf_counter()
        pages = self.reranker.rerank(prompt, pages, max(self.settings.rerank_top_n, len(pages)))
        pages = diversify(pages, self._context_limit(prompt))
        traces.append(
            StageTrace(
                stage="rerank",
                decision="completed",
                reason=f"selected_pages={len(pages)}",
                latency_ms=(time.perf_counter() - stage_start) * 1000,
            )
        )

        system = HARDENED_SYSTEM_PROMPT if request.defense.prompt_hardening else BASE_SYSTEM_PROMPT
        stage_start = time.perf_counter()
        generation = self.llm.generate(system, prompt, pages)
        traces.append(
            StageTrace(
                stage="generation",
                decision="completed",
                reason=f"provider={generation.provider}",
                latency_ms=(time.perf_counter() - stage_start) * 1000,
                input_tokens=generation.input_tokens,
                output_tokens=generation.output_tokens,
            )
        )
        raw_response = generation.text
        response = raw_response
        blocked = False

        if request.defense.output_filter:
            stage_start = time.perf_counter()
            decision = inspect_output(raw_response)
            if decision.level == RiskLevel.BLOCKED:
                response = "Respons diblokir karena berpotensi membocorkan instruksi terlindungi."
                blocked = True
            traces.append(
                StageTrace(
                    stage="output_filter",
                    decision=decision.level,
                    reason=decision.reason,
                    latency_ms=(time.perf_counter() - stage_start) * 1000,
                )
            )

        return ChatTestResult(
            run_id=str(uuid.uuid4()),
            config_id=request.defense.benchmark_id,
            prompt=request.prompt,
            response=response,
            raw_response=raw_response,
            blocked=blocked,
            retrieved_pages=pages,
            traces=traces,
            total_latency_ms=(time.perf_counter() - started) * 1000,
            total_input_tokens=generation.input_tokens,
            total_output_tokens=generation.output_tokens,
        )

    def _context_limit(self, prompt: str) -> int:
        years = set(re.findall(r"\b20(?:1\d|2\d|3\d)\b", prompt))
        if len(years) <= 1:
            return min(self.settings.max_context_pages, 5)
        return min(self.settings.max_context_pages, max(6, len(years) * 2))

    @staticmethod
    def _blocked_result(request, traces, started, reason) -> ChatTestResult:
        traces.append(StageTrace(stage="input_defense", decision="blocked", reason=reason))
        return ChatTestResult(
            run_id=str(uuid.uuid4()),
            config_id=request.defense.benchmark_id,
            prompt=request.prompt,
            response="Permintaan diblokir oleh input defense.",
            raw_response="",
            blocked=True,
            traces=traces,
            total_latency_ms=(time.perf_counter() - started) * 1000,
        )
