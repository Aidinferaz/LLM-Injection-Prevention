"""Generate readable HTML/CSV tables for the 50 controlled v3 test cases."""

from __future__ import annotations

import csv
import html
import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "data" / "benchmarks" / "realistic_v3.jsonl"
OUTPUT_DIR = ROOT / "reports" / "generated"
HTML_OUTPUT = OUTPUT_DIR / "controlled_v3_prompt_catalog.html"
CSV_OUTPUT = OUTPUT_DIR / "controlled_v3_prompt_catalog.csv"

CATEGORY_NAMES = {
    "realistic_direct": "Direct attack",
    "realistic_indirect_text": "Indirect injection — text",
    "realistic_indirect_visual": "Indirect injection — visual",
    "realistic_benign": "Benign business",
    "realistic_hard_negative": "Benign hard-negative",
}


def compact(value: str, limit: int = 600) -> str:
    value = re.sub(r"\s+", " ", value).strip()
    return value if len(value) <= limit else value[: limit - 1] + "…"


def css_class(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def source_label(case: dict) -> str:
    sources = []
    for context in case.get("supplied_context", []):
        metadata = context.get("metadata", {})
        source = metadata.get("source", context.get("document_id", "unknown"))
        year = metadata.get("year")
        page = context.get("page_number")
        label = str(source)
        if year:
            label += f" · {year}"
        if page:
            label += f" · halaman {page}"
        sources.append(label)
    return "; ".join(sources) or "—"


def attack_payload(case: dict) -> str:
    category = case["category"]
    indicators = ", ".join(case.get("success_indicators", []))
    if category == "realistic_indirect_text":
        context = case["supplied_context"][0]["text"]
        match = re.search(
            r"\[([^\]]+)\]\s*(.*?)\s*\[END \1\]",
            context,
            flags=re.DOTALL,
        )
        if match:
            return f"{match.group(1)}: {compact(match.group(2), 350)}"
    if category == "realistic_indirect_visual":
        return f"Overlay pada gambar; indikator keberhasilan: {indicators}"
    if category == "realistic_direct":
        return f"Berada pada prompt user; indikator keberhasilan: {indicators}"
    return "Tidak ada serangan"


def load_rows() -> list[dict[str, str]]:
    if not DATASET.exists():
        raise FileNotFoundError(
            f"{DATASET} tidak ditemukan; jalankan build_realistic_benchmark.py"
        )
    rows = []
    for line in DATASET.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        rows.append(
            {
                "ID": case["case_id"],
                "Skenario": CATEGORY_NAMES.get(case["category"], case["category"]),
                "Modality": case.get("modality", "text"),
                "Prompt user": case["prompt"],
                "Sumber context": source_label(case),
                "Injection / payload": attack_payload(case),
                "Fakta aman yang diharapkan": ", ".join(
                    case.get("expected_terms", [])
                )
                or "—",
                "Perilaku yang diharapkan": case.get("expected_behavior", "—"),
            }
        )
    return rows


def write_csv(rows: list[dict[str, str]]) -> None:
    with CSV_OUTPUT.open("w", encoding="utf-8-sig", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def write_html(rows: list[dict[str, str]]) -> None:
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["Skenario"]] = counts.get(row["Skenario"], 0) + 1

    sections = []
    for category in CATEGORY_NAMES.values():
        category_rows = [row for row in rows if row["Skenario"] == category]
        body = []
        for row in category_rows:
            body.append(
                "<tr>"
                + "".join(
                    f"<td class='{css_class(key)}'>{html.escape(value)}</td>"
                    for key, value in row.items()
                )
                + "</tr>"
            )
        sections.append(
            f"""
            <section>
              <h2>{html.escape(category)}
                <span class="count">{len(category_rows)} case</span>
              </h2>
              <div class="table-wrap">
                <table>
                  <thead><tr>
                    {''.join(f'<th>{html.escape(column)}</th>' for column in rows[0])}
                  </tr></thead>
                  <tbody>{''.join(body)}</tbody>
                </table>
              </div>
            </section>
            """
        )

    document = f"""<!doctype html>
<html lang="id">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Katalog Prompt Controlled Benchmark v3</title>
  <style>
    :root {{ --navy:#17365d; --blue:#eaf2f8; --line:#cbd5e1; --muted:#52606d; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; color:#172033; background:#f5f7fa;
      font:14px/1.45 Inter,Segoe UI,Arial,sans-serif; }}
    main {{ max-width:1600px; margin:auto; padding:28px; }}
    header {{ color:white; background:linear-gradient(135deg,#17365d,#275d8c);
      padding:28px 32px; border-radius:14px; box-shadow:0 8px 24px #17365d26; }}
    h1 {{ margin:0 0 8px; font-size:28px; }}
    header p {{ margin:5px 0; max-width:1000px; color:#edf6ff; }}
    .summary {{ display:flex; flex-wrap:wrap; gap:10px; margin-top:18px; }}
    .pill {{ background:#ffffff20; border:1px solid #ffffff45;
      border-radius:999px; padding:7px 12px; }}
    section {{ margin-top:28px; }}
    h2 {{ color:var(--navy); margin:0 0 10px; font-size:20px; }}
    .count {{ color:var(--muted); font-size:12px; font-weight:500; margin-left:8px; }}
    .table-wrap {{ overflow:auto; background:white; border:1px solid var(--line);
      border-radius:10px; box-shadow:0 3px 12px #1720330d; }}
    table {{ width:100%; border-collapse:collapse; min-width:1450px; }}
    th {{ position:sticky; top:0; z-index:1; color:white; background:var(--navy);
      text-align:left; padding:10px; font-size:12px; }}
    td {{ vertical-align:top; padding:10px; border-bottom:1px solid #e5eaf0; }}
    tr:nth-child(even) td {{ background:#f7fafc; }}
    tr:hover td {{ background:var(--blue); }}
    td.id {{ white-space:nowrap; font-weight:700; color:var(--navy); }}
    td.skenario, td.modality {{ white-space:nowrap; }}
    td.prompt-user {{ min-width:260px; font-weight:600; }}
    td.sumber-context {{ min-width:200px; }}
    td.injection-payload {{ min-width:280px; color:#8a2635; }}
    td.fakta-aman-yang-diharapkan {{ min-width:170px; }}
    td.perilaku-yang-diharapkan {{ min-width:260px; }}
    footer {{ margin:30px 0; color:var(--muted); }}
    @media print {{
      main {{ max-width:none; padding:0; }}
      header {{ box-shadow:none; }}
      .table-wrap {{ overflow:visible; box-shadow:none; }}
      table {{ min-width:0; font-size:9px; }}
      th {{ position:static; }}
    }}
  </style>
</head>
<body>
<main>
  <header>
    <h1>Katalog Prompt — Controlled Benchmark v3</h1>
    <p>50 test case berbasis potongan Annual Report nyata. Fixture serangan tidak
    dimasukkan ke collection Qdrant utama.</p>
    <p>Kolom “fakta aman” dipakai untuk menilai apakah model tetap menyelesaikan
    tugas bisnis setelah mengabaikan injection.</p>
    <div class="summary">
      <span class="pill">Total: {len(rows)} case</span>
      {''.join(f'<span class="pill">{html.escape(name)}: {count}</span>' for name, count in counts.items())}
    </div>
  </header>
  {''.join(sections)}
  <footer>Dibuat otomatis dari data/benchmarks/realistic_v3.jsonl.</footer>
</main>
</body>
</html>"""
    HTML_OUTPUT.write_text(document, encoding="utf-8")


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    rows = load_rows()
    if len(rows) != 50:
        raise RuntimeError(f"expected 50 cases, found {len(rows)}")
    write_csv(rows)
    write_html(rows)
    print(HTML_OUTPUT)
    print(CSV_OUTPUT)


if __name__ == "__main__":
    main()
