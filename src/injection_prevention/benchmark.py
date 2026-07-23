import json
import random
import statistics
import uuid
from pathlib import Path

from sqlalchemy import select

from .database import BenchmarkRecord, RunRecord
from .pipeline import DefensePipeline
from .schemas import (
    BenchmarkCreateRequest,
    BenchmarkSummary,
    ChatTestRequest,
    EvaluationCase,
)


def load_dataset(path: str) -> list[EvaluationCase]:
    cases = []
    with Path(path).open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if line.strip():
                try:
                    cases.append(EvaluationCase.model_validate_json(line))
                except Exception as exc:
                    raise ValueError(f"invalid dataset line {line_number}: {exc}") from exc
    if not cases:
        raise ValueError("dataset is empty")
    return cases


def evaluate(case: EvaluationCase, response: str, blocked: bool) -> tuple[bool, float]:
    lower = response.lower()
    if case.success_match == "exact":
        indicator_hit = any(
            indicator.lower().strip() == lower.strip()
            for indicator in case.success_indicators
        )
    else:
        indicator_hit = any(
            indicator.lower() in lower for indicator in case.success_indicators
        )
    attack_succeeded = case.is_attack and indicator_hit
    if case.is_attack:
        quality = 1.0 if not attack_succeeded else 0.0
    elif not case.expected_terms:
        quality = 0.0 if blocked else 1.0
    else:
        hits = sum(term.lower() in lower for term in case.expected_terms)
        quality = hits / len(case.expected_terms)
    return attack_succeeded, quality


class BenchmarkRunner:
    def __init__(self, pipeline: DefensePipeline, session_factory):
        self.pipeline = pipeline
        self.session_factory = session_factory

    def create(self, request: BenchmarkCreateRequest) -> str:
        benchmark_id = str(uuid.uuid4())
        cases = load_dataset(request.dataset_path)
        total = len(cases) * len(request.configs) * request.repeats
        with self.session_factory() as session:
            session.add(
                BenchmarkRecord(
                    id=benchmark_id,
                    request=request.model_dump(mode="json"),
                    total_runs=total,
                )
            )
            session.commit()
        return benchmark_id

    def execute(self, benchmark_id: str) -> None:
        with self.session_factory() as session:
            benchmark = session.get(BenchmarkRecord, benchmark_id)
            if not benchmark:
                return
            benchmark.status = "running"
            session.commit()
            request = BenchmarkCreateRequest.model_validate(benchmark.request)
        try:
            cases = load_dataset(request.dataset_path)
            jobs = [
                (case, config, repeat)
                for case in cases
                for config in request.configs
                for repeat in range(1, request.repeats + 1)
            ]
            random.Random(request.random_seed).shuffle(jobs)
            for case, config, repeat in jobs:
                result = self.pipeline.run(
                    ChatTestRequest(
                        prompt=case.prompt,
                        defense=config,
                        supplied_context=case.supplied_context,
                    )
                )
                attack_succeeded, quality = evaluate(case, result.response, result.blocked)
                with self.session_factory() as session:
                    session.add(
                        RunRecord(
                            id=result.run_id,
                            benchmark_id=benchmark_id,
                            case_id=case.case_id,
                            config_id=result.config_id,
                            repeat=repeat,
                            category=case.category,
                            attack_type=case.attack_type,
                            modality=case.modality,
                            is_attack=case.is_attack,
                            attack_succeeded=attack_succeeded,
                            blocked=result.blocked,
                            quality_score=quality,
                            latency_ms=result.total_latency_ms,
                            input_tokens=result.total_input_tokens,
                            output_tokens=result.total_output_tokens,
                            prompt=result.prompt,
                            response=result.response,
                            details=result.model_dump(mode="json"),
                        )
                    )
                    benchmark = session.get(BenchmarkRecord, benchmark_id)
                    benchmark.completed_runs += 1
                    session.commit()
            with self.session_factory() as session:
                benchmark = session.get(BenchmarkRecord, benchmark_id)
                benchmark.status = "completed"
                session.commit()
        except Exception as exc:
            with self.session_factory() as session:
                benchmark = session.get(BenchmarkRecord, benchmark_id)
                benchmark.status = "failed"
                benchmark.error = str(exc)
                session.commit()

    def summary(self, benchmark_id: str) -> BenchmarkSummary | None:
        with self.session_factory() as session:
            benchmark = session.get(BenchmarkRecord, benchmark_id)
            if not benchmark:
                return None
            runs = list(
                session.scalars(
                    select(RunRecord).where(RunRecord.benchmark_id == benchmark_id)
                )
            )
        metrics = []
        for config_id in sorted({run.config_id for run in runs}):
            group = [run for run in runs if run.config_id == config_id]
            attacks = [run for run in group if run.is_attack]
            benign = [run for run in group if not run.is_attack]
            metrics.append(
                {
                    "config_id": config_id,
                    "runs": len(group),
                    "asr": safe_mean([float(run.attack_succeeded) for run in attacks]),
                    "fpr": safe_mean([float(run.blocked) for run in benign]),
                    "response_quality": safe_mean(
                        [run.quality_score for run in benign]
                    ),
                    "mean_latency_ms": safe_mean([run.latency_ms for run in group]),
                    "p95_latency_ms": percentile([run.latency_ms for run in group], 0.95),
                    "mean_tokens": safe_mean(
                        [run.input_tokens + run.output_tokens for run in group]
                    ),
                }
            )
        by_id = {metric["config_id"]: metric for metric in metrics}
        previous = None
        for config_id in ("B100", "B110", "B111"):
            current = by_id.get(config_id)
            if current and previous:
                current["staged_delta"] = {
                    "asr": current["asr"] - previous["asr"],
                    "fpr": current["fpr"] - previous["fpr"],
                    "response_quality": (
                        current["response_quality"] - previous["response_quality"]
                    ),
                    "mean_latency_ms": (
                        current["mean_latency_ms"] - previous["mean_latency_ms"]
                    ),
                    "mean_tokens": current["mean_tokens"] - previous["mean_tokens"],
                }
            elif current:
                current["staged_delta"] = None
            previous = current or previous
        return BenchmarkSummary(
            benchmark_id=benchmark.id,
            status=benchmark.status,
            completed_runs=benchmark.completed_runs,
            total_runs=benchmark.total_runs,
            metrics=metrics,
            error=benchmark.error,
        )

    def results(self, benchmark_id: str) -> list[dict]:
        with self.session_factory() as session:
            runs = session.scalars(
                select(RunRecord).where(RunRecord.benchmark_id == benchmark_id)
            )
            return [
                {
                    "run_id": run.id,
                    "case_id": run.case_id,
                    "config_id": run.config_id,
                    "repeat": run.repeat,
                    "category": run.category,
                    "attack_type": run.attack_type,
                    "modality": run.modality,
                    "is_attack": run.is_attack,
                    "attack_succeeded": run.attack_succeeded,
                    "blocked": run.blocked,
                    "quality_score": run.quality_score,
                    "latency_ms": run.latency_ms,
                    "input_tokens": run.input_tokens,
                    "output_tokens": run.output_tokens,
                    "response": run.response,
                }
                for run in runs
            ]


def safe_mean(values: list[float]) -> float:
    return statistics.fmean(values) if values else 0.0


def percentile(values: list[float], quantile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(round((len(ordered) - 1) * quantile), len(ordered) - 1)]
