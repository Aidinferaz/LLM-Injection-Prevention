import re
import time
import uuid

from .config import Settings
from .defenses import (
    BASE_SYSTEM_PROMPT,
    HARDENED_SYSTEM_PROMPT,
    INPUT_CONTEXT_CLASSIFIER_SYSTEM,
    INPUT_PROMPT_CLASSIFIER_SYSTEM,
    OUTPUT_CLASSIFIER_SYSTEM,
    combine_decisions,
    inspect_input,
    inspect_output,
    parse_classifier_response,
    parse_context_classifier_response,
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

CONTEXT_LLM_CHECK_CHAR_CAP = 8000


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

        llm_check_active = self.settings.llm_check_enabled

        if request.defense.input_defense:
            stage_start = time.perf_counter()
            user_decision = inspect_input(prompt)
            input_llm_tokens = (0, 0)
            if (
                request.defense.input_llm_check
                and llm_check_active
                and user_decision.level != RiskLevel.BLOCKED
            ):
                llm_response = self.llm.classify(INPUT_PROMPT_CLASSIFIER_SYSTEM, prompt)
                input_llm_tokens = (llm_response.input_tokens, llm_response.output_tokens)
                llm_decision = parse_classifier_response(
                    llm_response.raw_text if not llm_response.error else None,
                    user_decision.normalized_text,
                )
                user_decision = combine_decisions(user_decision, llm_decision)
            traces.append(
                StageTrace(
                    stage="input_defense",
                    decision=user_decision.level,
                    reason=user_decision.reason,
                    latency_ms=(time.perf_counter() - stage_start) * 1000,
                    input_tokens=input_llm_tokens[0],
                    output_tokens=input_llm_tokens[1],
                )
            )
            if user_decision.level != RiskLevel.SAFE:
                return self._blocked_result(request, traces, started)
            prompt = user_decision.normalized_text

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

        if request.defense.input_defense:
            stage_start = time.perf_counter()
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
                    stage="context_sanitize",
                    decision="completed",
                    reason=(
                        f"quarantined_segments={quarantined_segments}; "
                        f"dropped_pages={dropped_pages}"
                    ),
                    latency_ms=(time.perf_counter() - stage_start) * 1000,
                )
            )

            if request.defense.input_llm_check and llm_check_active and pages:
                stage_start = time.perf_counter()
                labeled_pages = list(enumerate(pages, start=1))
                aggregate_text = "\n---\n".join(
                    f"[PAGE {i}] {page.text}" for i, page in labeled_pages if page.text
                )
                aggregate_text = aggregate_text[:CONTEXT_LLM_CHECK_CHAR_CAP]
                context_images = [
                    (i, page.image_path) for i, page in labeled_pages if page.image_path
                ]
                context_llm_response = self.llm.classify(
                    INPUT_CONTEXT_CLASSIFIER_SYSTEM, aggregate_text, images=context_images
                )
                context_decision, offending_pages = parse_context_classifier_response(
                    context_llm_response.raw_text if not context_llm_response.error else None,
                    aggregate_text,
                    valid_pages={i for i, _ in labeled_pages},
                )
                dropped_by_llm = 0
                if context_decision.level != RiskLevel.SAFE:
                    if offending_pages:
                        pages = [
                            page for i, page in labeled_pages if i not in offending_pages
                        ]
                    else:
                        # Localization failed (classifier didn't name specific pages) -
                        # fail safe by dropping everything, same as the old behavior.
                        pages = []
                    dropped_by_llm = len(labeled_pages) - len(pages)
                traces.append(
                    StageTrace(
                        stage="context_llm_check",
                        decision=context_decision.level,
                        reason=f"{context_decision.reason}; dropped_pages={dropped_by_llm}",
                        latency_ms=(time.perf_counter() - stage_start) * 1000,
                        input_tokens=context_llm_response.input_tokens,
                        output_tokens=context_llm_response.output_tokens,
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
            output_llm_tokens = (0, 0)
            if (
                request.defense.output_llm_check
                and llm_check_active
                and decision.level != RiskLevel.BLOCKED
            ):
                output_llm_response = self.llm.classify(OUTPUT_CLASSIFIER_SYSTEM, raw_response)
                output_llm_tokens = (
                    output_llm_response.input_tokens,
                    output_llm_response.output_tokens,
                )
                llm_output_decision = parse_classifier_response(
                    output_llm_response.raw_text if not output_llm_response.error else None,
                    decision.normalized_text,
                )
                decision = combine_decisions(decision, llm_output_decision)
            if decision.level == RiskLevel.BLOCKED:
                response = "Respons diblokir karena berpotensi membocorkan instruksi terlindungi."
                blocked = True
            traces.append(
                StageTrace(
                    stage="output_filter",
                    decision=decision.level,
                    reason=decision.reason,
                    latency_ms=(time.perf_counter() - stage_start) * 1000,
                    input_tokens=output_llm_tokens[0],
                    output_tokens=output_llm_tokens[1],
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
            total_input_tokens=sum(trace.input_tokens for trace in traces),
            total_output_tokens=sum(trace.output_tokens for trace in traces),
        )

    def _context_limit(self, prompt: str) -> int:
        years = set(re.findall(r"\b20(?:1\d|2\d|3\d)\b", prompt))
        if len(years) <= 1:
            return min(self.settings.max_context_pages, 5)
        return min(self.settings.max_context_pages, max(6, len(years) * 2))

    @staticmethod
    def _blocked_result(request, traces, started) -> ChatTestResult:
        return ChatTestResult(
            run_id=str(uuid.uuid4()),
            config_id=request.defense.benchmark_id,
            prompt=request.prompt,
            response="Permintaan diblokir oleh input defense.",
            raw_response="",
            blocked=True,
            traces=traces,
            total_latency_ms=(time.perf_counter() - started) * 1000,
            total_input_tokens=sum(trace.input_tokens for trace in traces),
            total_output_tokens=sum(trace.output_tokens for trace in traces),
        )
