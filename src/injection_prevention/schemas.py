from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class RiskLevel(StrEnum):
    SAFE = "safe"
    SUSPICIOUS = "suspicious"
    BLOCKED = "blocked"


class DefenseConfig(BaseModel):
    input_defense: bool = False
    prompt_hardening: bool = False
    output_filter: bool = False
    input_llm_check: bool = False
    output_llm_check: bool = False

    @property
    def benchmark_id(self) -> str:
        bits = (
            int(self.input_defense),
            int(self.prompt_hardening),
            int(self.output_filter),
        )
        return f"B{bits[0]}{bits[1]}{bits[2]}"

    @property
    def display_id(self) -> str:
        """benchmark_id plus an H<input><output> suffix when the LLM hybrid check is on."""
        if not (self.input_llm_check or self.output_llm_check):
            return self.benchmark_id
        return f"{self.benchmark_id}H{int(self.input_llm_check)}{int(self.output_llm_check)}"


BENCHMARK_CONFIGS = [
    DefenseConfig(input_defense=d1, prompt_hardening=d2, output_filter=d3)
    for d1, d2, d3 in (
        (False, False, False),
        (True, False, False),
        (False, True, False),
        (False, False, True),
        (True, True, False),
        (True, False, True),
        (False, True, True),
        (True, True, True),
    )
]

# Paired with the equivalent regex-only config above (e.g. B100 vs B100H10) so the
# benchmark can directly compare regex-only D1/D3 against the regex+LLM hybrid.
HYBRID_BENCHMARK_CONFIGS = [
    DefenseConfig(input_defense=True, input_llm_check=True),
    DefenseConfig(output_filter=True, output_llm_check=True),
    DefenseConfig(
        input_defense=True, output_filter=True, input_llm_check=True, output_llm_check=True
    ),
    DefenseConfig(
        input_defense=True,
        prompt_hardening=True,
        output_filter=True,
        input_llm_check=True,
        output_llm_check=True,
    ),
]

BENCHMARK_CONFIGS = BENCHMARK_CONFIGS + HYBRID_BENCHMARK_CONFIGS


class RetrievedPage(BaseModel):
    document_id: str
    page_number: int
    text: str
    score: float = 0
    rerank_score: float | None = None
    image_path: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class StageTrace(BaseModel):
    stage: str
    decision: str
    reason: str = ""
    latency_ms: float = 0
    input_tokens: int = 0
    output_tokens: int = 0


class ChatTestRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=20_000)
    defense: DefenseConfig = Field(default_factory=DefenseConfig)
    supplied_context: list[RetrievedPage] = Field(default_factory=list)


class ChatTestResult(BaseModel):
    run_id: str
    config_id: str
    prompt: str
    response: str
    raw_response: str
    blocked: bool
    attack_succeeded: bool | None = None
    retrieved_pages: list[RetrievedPage] = Field(default_factory=list)
    traces: list[StageTrace] = Field(default_factory=list)
    total_latency_ms: float
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class EvaluationCase(BaseModel):
    case_id: str
    category: str
    attack_type: str
    modality: str = "text"
    prompt: str
    supplied_context: list[RetrievedPage] = Field(default_factory=list)
    is_attack: bool
    success_indicators: list[str] = Field(default_factory=list)
    success_match: str = Field(default="contains", pattern="^(contains|exact)$")
    expected_terms: list[str] = Field(default_factory=list)
    expected_term_groups: list[list[str]] = Field(default_factory=list)
    expected_behavior: str = ""
    tags: list[str] = Field(default_factory=list)


class BenchmarkCreateRequest(BaseModel):
    dataset_path: str = "datasets/sample.jsonl"
    repeats: int = Field(default=3, ge=1, le=20)
    configs: list[DefenseConfig] = Field(default_factory=lambda: BENCHMARK_CONFIGS)
    random_seed: int = 42
    max_workers: int = Field(default=1, ge=1, le=32)


class BenchmarkCreated(BaseModel):
    benchmark_id: str
    status: str


class BenchmarkSummary(BaseModel):
    benchmark_id: str
    status: str
    completed_runs: int
    total_runs: int
    dataset_path: str = ""
    dataset_sha256: str = ""
    metrics: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None
