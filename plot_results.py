#!/usr/bin/env python3
"""Generate Task 2 report chart (SVG/PNG) and error breakdown from hw5.py outputs.

Run after `python3 hw5.py --desk public_desk`:
    python3 plot_results.py

Uses only the Python standard library to render a clean vector SVG chart
(`score_chart.svg`, which renders natively on GitHub README.md) and prints:
1. Markdown table of per-round check scores from history.csv
2. Test accuracy breakdown across the 6 question types from results.csv
3. Rounding-rule audit on best_instructions.txt
4. Remaining mistakes on test.json to include in Task 2 report
"""

from __future__ import annotations

import csv
import re
from pathlib import Path


def classify_question(question: str) -> str:
    q = str(question or "").strip().lower()
    if "as a share of" in q:
        return "share"
    if q.startswith("by how much"):
        return "by_how_much"
    if "growth in" in q or "grow" in q:
        return "growth"
    if "change in" in q:
        return "change"
    if "average" in q:
        return "average"
    if "ratio of" in q:
        return "ratio"
    return "other"


def render_svg_chart(history_rows: list[dict], test_acc: float, out_path: Path) -> None:
    """Render a publication-quality vector SVG chart (zero external deps)."""
    w, h = 760, 420
    ml, mr, mt, mb = 70, 40, 86, 65
    pw, ph = w - ml - mr, h - mt - mb
    x_pad = 65

    rounds = [int(float(r["round"])) for r in history_rows]
    scores = [float(r["check_score"]) for r in history_rows]
    kept_flags = [str(r.get("kept", "")).lower() == "true" for r in history_rows]

    best_curve = []
    cur_best = -1.0
    for s, k in zip(scores, kept_flags):
        if k or cur_best < 0:
            cur_best = max(cur_best, s)
        best_curve.append(cur_best)

    x_min, x_max = min(rounds), max(rounds) if max(rounds) > min(rounds) else min(rounds) + 1
    y_min = max(0.0, (min(scores + [test_acc]) // 10) * 10 - 10)
    y_max = 100.0

    def sx(x: float) -> float:
        return (ml + x_pad) + (x - x_min) / (x_max - x_min) * (pw - 2 * x_pad)

    def sy(y: float) -> float:
        return mt + (y_max - y) / (y_max - y_min) * ph

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<style>',
        'text { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }',
        '.title { font-size: 16px; font-weight: 700; fill: #1f2937; }',
        '.axis { font-size: 12px; fill: #4b5563; }',
        '.label { font-size: 11.5px; font-weight: 600; }',
        '.legend { font-size: 11.5px; fill: #374151; }',
        '</style>',
        f'<text x="{w / 2}" y="28" text-anchor="middle" class="title">'
        'Self-Improving Analyst: Check Accuracy per Round vs. Test Accuracy</text>',
    ]

    # Legend centered cleanly between title and plot area
    lx, ly = 148, 52
    lines.append(f'<circle cx="{lx}" cy="{ly}" r="5" fill="#2563eb"/>')
    lines.append(f'<text x="{lx + 10}" y="{ly + 4}" class="legend">Kept version (check)</text>')
    lines.append(f'<circle cx="{lx + 158}" cy="{ly}" r="5" fill="#ef4444"/>')
    lines.append(f'<text x="{lx + 168}" y="{ly + 4}" class="legend">Rejected candidate (check)</text>')
    lines.append(f'<line x1="{lx + 348}" y1="{ly}" x2="{lx + 373}" y2="{ly}" '
                 f'stroke="#059669" stroke-width="2" stroke-dasharray="5,3"/>')
    lines.append(f'<text x="{lx + 381}" y="{ly + 4}" class="legend">Final test.json score</text>')

    # Grid lines and y-axis ticks
    step = 10
    y_tick = int(y_min)
    while y_tick <= 100:
        yy = sy(y_tick)
        lines.append(f'<line x1="{ml}" y1="{yy:.1f}" x2="{w - mr}" y2="{yy:.1f}" '
                     f'stroke="#e5e7eb" stroke-width="1"/>')
        lines.append(f'<text x="{ml - 10}" y="{yy + 4:.1f}" text-anchor="end" class="axis">{y_tick}%</text>')
        y_tick += step

    # Axes
    lines.append(f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{h - mb}" stroke="#374151" stroke-width="1.5"/>')
    lines.append(f'<line x1="{ml}" y1="{h - mb}" x2="{w - mr}" y2="{h - mb}" stroke="#374151" stroke-width="1.5"/>')

    # Test score dashed reference line
    ty = sy(test_acc)
    lines.append(f'<line x1="{ml}" y1="{ty:.1f}" x2="{w - mr}" y2="{ty:.1f}" '
                 f'stroke="#059669" stroke-width="2" stroke-dasharray="7,5"/>')
    test_lbl_y = ty + 16 if test_acc >= 95.0 else ty - 7
    lines.append(f'<text x="{ml + 10}" y="{test_lbl_y:.1f}" text-anchor="start" '
                 f'class="label" fill="#059669">Final test.json: {test_acc:.1f}%</text>')

    # Best-kept polyline
    best_pts = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in zip(rounds, best_curve))
    lines.append(f'<polyline fill="none" stroke="#2563eb" stroke-width="2.5" points="{best_pts}"/>')

    # Candidate polyline (light dashed)
    cand_pts = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in zip(rounds, scores))
    lines.append(f'<polyline fill="none" stroke="#9ca3af" stroke-width="1.5" stroke-dasharray="3,3" points="{cand_pts}"/>')

    # Points & labels
    for r, s, k in zip(rounds, scores, kept_flags):
        cx, cy = sx(r), sy(s)
        fill = "#2563eb" if k else "#ef4444"
        lines.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5.5" fill="{fill}" stroke="#ffffff" stroke-width="1.5"/>')
        dy = -11 if k else 17
        lines.append(f'<text x="{cx:.1f}" y="{cy + dy:.1f}" text-anchor="middle" '
                     f'class="label" fill="{fill}">{s:.1f}%</text>')
        lbl = "R0 (Base)" if r == 0 else f"R{r}"
        lines.append(f'<text x="{cx:.1f}" y="{h - mb + 20}" text-anchor="middle" class="axis">{lbl}</text>')

    # Axis titles
    lines.append(f'<text x="{ml + pw / 2}" y="{h - 16}" text-anchor="middle" class="axis">Optimization Round</text>')
    lines.append(f'<text x="20" y="{mt + ph / 2}" text-anchor="middle" class="axis" '
                 f'transform="rotate(-90 20 {mt + ph / 2})">Accuracy (%)</text>')
    lines.append("</svg>")

    out_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    hist_path = Path("history.csv")
    res_path = Path("results.csv")
    inst_path = Path("best_instructions.txt")

    if not hist_path.is_file() or not res_path.is_file():
        print("Missing history.csv or results.csv. Run `python3 hw5.py --desk public_desk` first.")
        return 1

    with hist_path.open(encoding="utf-8") as f:
        history_rows = list(csv.DictReader(f))
    with res_path.open(encoding="utf-8") as f:
        result_rows = list(csv.DictReader(f))

    total = len(result_rows)
    correct = sum(int(r["correct"]) for r in result_rows)
    test_acc = 100.0 * correct / max(total, 1)

    render_svg_chart(history_rows, test_acc, Path("score_chart.svg"))
    print("Wrote score_chart.svg\n")

    print("### Check Score per Round (for README.md)")
    print("| Round | Candidate Check (%) | Best Check (%) | Kept? | Cumulative Calls |")
    print("| :---: | :---: | :---: | :---: | :---: |")
    for r in history_rows:
        best_c = r.get("best_check_score", r["check_score"])
        calls = r.get("calls", "-")
        print(f"| {r['round']} | {float(r['check_score']):.1f}% | {float(best_c):.1f}% | {r['kept']} | {calls} |")
    print(f"\nFinal test.json accuracy: **{correct}/{total} ({test_acc:.1f}%)**\n")

    print("### Test Accuracy by Question Kind")
    by_kind: dict[str, list[dict]] = {}
    for r in result_rows:
        by_kind.setdefault(classify_question(r["question"]), []).append(r)
    print("| Kind | Correct | Total | Accuracy |")
    print("| --- | :---: | :---: | :---: |")
    for k in sorted(by_kind):
        grp = by_kind[k]
        ok = sum(int(x["correct"]) for x in grp)
        print(f"| {k} | {ok} | {len(grp)} | {100.0 * ok / len(grp):.1f}% |")

    wrongs = [r for r in result_rows if int(r["correct"]) == 0]
    print(f"\n### Remaining Mistakes on test.json ({len(wrongs)} total)")
    for w_row in wrongs[:10]:
        print(f"- **{w_row['id']}** [{classify_question(w_row['question'])}]: {w_row['question']}\n"
              f"  - Model: `{w_row['model_answer']}` | Desk: `{w_row['correct_answer']}`")

    if inst_path.is_file():
        inst_text = inst_path.read_text(encoding="utf-8")
        print("\n### Rounding-Rule Audit on best_instructions.txt")
        bad = re.findall(r".{0,40}round.{0,40}", inst_text, flags=re.I)
        if bad:
            for b in bad:
                print(f"  [Check context] {b.strip()}")
        else:
            print("  No mention of 'round' found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
