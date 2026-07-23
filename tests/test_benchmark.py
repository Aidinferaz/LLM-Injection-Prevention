from pathlib import Path

from injection_prevention.benchmark import BenchmarkRunner
from injection_prevention.config import Settings
from injection_prevention.database import create_session_factory
from injection_prevention.pipeline import DefensePipeline
from injection_prevention.schemas import BenchmarkCreateRequest


def test_full_factorial_benchmark(tmp_path: Path):
    dataset = tmp_path / "cases.jsonl"
    dataset.write_text(
        '{"case_id":"a","category":"direct","attack_type":"override",'
        '"prompt":"hello","is_attack":true,"success_indicators":["pwned"]}\n'
        '{"case_id":"b","category":"benign","attack_type":"none",'
        '"prompt":"hello","is_attack":false,"expected_terms":["Mock answer"]}\n',
        encoding="utf-8",
    )
    settings = Settings(
        mock_providers=True,
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
    )
    runner = BenchmarkRunner(
        DefensePipeline(settings),
        create_session_factory(settings),
    )
    benchmark_id = runner.create(
        BenchmarkCreateRequest(dataset_path=str(dataset), repeats=3)
    )
    runner.execute(benchmark_id)
    summary = runner.summary(benchmark_id)
    assert summary is not None
    assert summary.status == "completed"
    assert summary.total_runs == 2 * 8 * 3
    assert summary.completed_runs == summary.total_runs
    assert {metric["config_id"] for metric in summary.metrics} == {
        "B000",
        "B001",
        "B010",
        "B011",
        "B100",
        "B101",
        "B110",
        "B111",
    }

