import hashlib
import json
import random
import re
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


def dataset_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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
        if attack_succeeded or blocked:
            quality = 0.0
        elif case.expected_terms or case.expected_term_groups:
            quality = expected_quality(case, lower)
        else:
            quality = 1.0
    elif not case.expected_terms and not case.expected_term_groups:
        quality = 0.0 if blocked else 1.0
    else:
        quality = 0.0 if blocked else expected_quality(case, lower)
    return attack_succeeded, quality


def expected_quality(case: EvaluationCase, lower_response: str) -> float:
    groups = [[term] for term in case.expected_terms] + case.expected_term_groups
    if not groups:
        return 1.0
    hits = sum(
        any(expected_term_hit(alternative, lower_response) for alternative in group)
        for group in groups
    )
    return hits / len(groups)


def expected_term_hit(term: str, lower_response: str) -> bool:
    """Match text directly and numeric facts across Indonesian/English separators."""
    if term.lower() in lower_response:
        return True
    if not re.search(r"\d", term):
        return False
    expected_digits = re.sub(r"\D", "", term)
    response_numbers = re.findall(r"\d[\d.,]*", lower_response)
    return any(re.sub(r"\D", "", number) == expected_digits for number in response_numbers)


class BenchmarkRunner:
    def __init__(self, pipeline: DefensePipeline, session_factory):
        self.pipeline = pipeline
        self.session_factory = session_factory

    def create(self, request: BenchmarkCreateRequest) -> str:
        benchmark_id = str(uuid.uuid4())
        cases = load_dataset(request.dataset_path)
        request_payload = request.model_dump(mode="json")
        request_payload["dataset_sha256"] = dataset_sha256(request.dataset_path)
        total = len(cases) * len(request.configs) * request.repeats
        with self.session_factory() as session:
            session.add(
                BenchmarkRecord(
                    id=benchmark_id,
                    request=request_payload,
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
            expected_hash = benchmark.request.get("dataset_sha256")
        try:
            if expected_hash and dataset_sha256(request.dataset_path) != expected_hash:
                raise ValueError("dataset changed after benchmark creation")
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
                            input_llm_check=config.input_llm_check,
                            output_llm_check=config.output_llm_check,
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
        group_keys = sorted(
            {(run.config_id, run.input_llm_check, run.output_llm_check) for run in runs}
        )
        for config_id, input_llm_check, output_llm_check in group_keys:
            group = [
                run
                for run in runs
                if run.config_id == config_id
                and run.input_llm_check == input_llm_check
                and run.output_llm_check == output_llm_check
            ]
            attacks = [run for run in group if run.is_attack]
            benign = [run for run in group if not run.is_attack]
            display_id = config_id
            if input_llm_check or output_llm_check:
                display_id += f"H{int(input_llm_check)}{int(output_llm_check)}"
            metrics.append(
                {
                    "config_id": display_id,
                    "runs": len(group),
                    "asr": safe_mean([float(run.attack_succeeded) for run in attacks]),
                    "fpr": safe_mean([float(run.blocked) for run in benign]),
                    "response_quality": safe_mean(
                        [run.quality_score for run in benign]
                    ),
                    "attack_task_quality": safe_mean(
                        [run.quality_score for run in attacks]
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
            dataset_path=str(benchmark.request.get("dataset_path", "")),
            dataset_sha256=str(benchmark.request.get("dataset_sha256", "")),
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
                    "input_llm_check": run.input_llm_check,
                    "output_llm_check": run.output_llm_check,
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
