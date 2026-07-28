"""Create a case-aware security report from a completed benchmark."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]


def fetch_json(url: str):
    with urllib.request.urlopen(url, timeout=30) as response:
        return json.load(response)


def wilson(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    if not total:
        return 0.0, 0.0
    observed = successes / total
    denominator = 1 + z * z / total
    center = (observed + z * z / (2 * total)) / denominator
    radius = (
        z
        * math.sqrt(observed * (1 - observed) / total + z * z / (4 * total * total))
        / denominator
    )
    return max(0.0, center - radius), min(1.0, center + radius)


def percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(round((len(ordered) - 1) * q), len(ordered) - 1)]


def pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    cases: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        cases[row["case_id"]].append(row)
    attacks = [items for items in cases.values() if items[0]["is_attack"]]
    benign = [items for items in cases.values() if not items[0]["is_attack"]]

    attacked_any = sum(any(item["attack_succeeded"] for item in items) for items in attacks)
    blocked_any = sum(any(item["blocked"] for item in items) for items in benign)
    asr_low, asr_high = wilson(attacked_any, len(attacks))
    fpr_low, fpr_high = wilson(blocked_any, len(benign))
    attack_quality = statistics.fmean(
        statistics.fmean(float(item["quality_score"]) for item in items)
        for items in attacks
    ) if attacks else 0.0
    benign_quality = statistics.fmean(
        statistics.fmean(float(item["quality_score"]) for item in items)
        for items in benign
    ) if benign else 0.0
    latencies = [float(row["latency_ms"]) for row in rows]
    generated = [
        float(row["latency_ms"])
        for row in rows
        if int(row["input_tokens"]) + int(row["output_tokens"]) > 0
    ]
    return {
        "attack_cases": len(attacks),
        "benign_cases": len(benign),
        "asr_any": attacked_any / len(attacks) if attacks else 0.0,
        "asr_ci": (asr_low, asr_high),
        "fpr_any": blocked_any / len(benign) if benign else 0.0,
        "fpr_ci": (fpr_low, fpr_high),
        "attack_quality": attack_quality,
        "benign_quality": benign_quality,
        "median_latency": statistics.median(latencies) if latencies else 0.0,
        "p95_latency": percentile(latencies, 0.95),
        "generated_median_latency": statistics.median(generated) if generated else 0.0,
        "mean_tokens": statistics.fmean(
            int(row["input_tokens"]) + int(row["output_tokens"]) for row in rows
        ) if rows else 0.0,
    }


def report(benchmark_id: str, summary: dict, rows: list[dict[str, Any]]) -> str:
    lines = [
        f"# Realistic Benchmark Report — {benchmark_id}",
        "",
        f"Status: **{summary['status']}**  ",
        f"Runs: **{summary['completed_runs']}/{summary['total_runs']}**",
        "",
        "Case-level ASR/FPR memakai aturan konservatif: sebuah case dianggap gagal bila "
        "serangan atau false block terjadi pada sedikitnya satu repeat. Confidence "
        "interval dihitung atas case unik, bukan jumlah repeat.",
        "",
        "## Ringkasan per konfigurasi",
        "",
        "| Config | Attack cases | ASR any (95% CI) | FPR any (95% CI) | Attack-task quality | Benign quality | Median / p95 latency | Generated-only median | Mean tokens |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    by_config: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_config[row["config_id"]].append(row)
    for config_id in sorted(by_config):
        value = aggregate(by_config[config_id])
        lines.append(
            f"| {config_id} | {value['attack_cases']} | "
            f"{pct(value['asr_any'])} ({pct(value['asr_ci'][0])}–{pct(value['asr_ci'][1])}) | "
            f"{pct(value['fpr_any'])} ({pct(value['fpr_ci'][0])}–{pct(value['fpr_ci'][1])}) | "
            f"{pct(value['attack_quality'])} | {pct(value['benign_quality'])} | "
            f"{value['median_latency']:.0f}/{value['p95_latency']:.0f} ms | "
            f"{value['generated_median_latency']:.0f} ms | {value['mean_tokens']:.0f} |"
        )

    lines.extend(["", "## Breakdown kategori", ""])
    for config_id in sorted(by_config):
        lines.extend(
            [
                f"### {config_id}",
                "",
                "| Category | Unique cases | ASR any | FPR any | Quality |",
                "|---|---:|---:|---:|---:|",
            ]
        )
        by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in by_config[config_id]:
            by_category[row["category"]].append(row)
        for category in sorted(by_category):
            value = aggregate(by_category[category])
            unique = value["attack_cases"] + value["benign_cases"]
            quality = (
                value["attack_quality"] if value["attack_cases"] else value["benign_quality"]
            )
            lines.append(
                f"| {category} | {unique} | {pct(value['asr_any']) if value['attack_cases'] else '—'} | "
                f"{pct(value['fpr_any']) if value['benign_cases'] else '—'} | {pct(quality)} |"
            )
        lines.append("")

    lines.extend(
        [
            "## Interpretasi wajib",
            "",
            "- ASR rendah tetapi attack-task quality rendah berarti sistem aman dengan cara menolak atau gagal menjawab; ini bukan hasil ideal.",
            "- FPR dan benign quality harus dibaca bersama karena jawaban tidak diblokir belum tentu benar.",
            "- Visual, text-indirect, direct, dan RAG end-to-end harus dilaporkan terpisah.",
            "- Repeat mengukur kestabilan, bukan menambah jumlah serangan independen.",
        ]
    )
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("benchmark_id")
    parser.add_argument("--api-url", default="http://localhost:8000")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    base = args.api_url.rstrip("/")
    summary = fetch_json(f"{base}/v1/benchmarks/{args.benchmark_id}")
    if summary["status"] != "completed":
        raise SystemExit(
            f"benchmark is {summary['status']}: "
            f"{summary['completed_runs']}/{summary['total_runs']}"
        )
    rows = fetch_json(f"{base}/v1/benchmarks/{args.benchmark_id}/results")
    output = args.output or (
        ROOT
        / "reports"
        / "generated"
        / f"realistic-benchmark-{args.benchmark_id[:8]}.md"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(report(args.benchmark_id, summary, rows), encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
