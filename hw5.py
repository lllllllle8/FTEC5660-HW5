#!/usr/bin/env python3
"""FTEC5660 HW5 starter: a self-improving analyst for an equity research desk.

How this file works
-------------------
Step 1. You run:  python3 hw5.py --desk public_desk
Step 2. The provided code loads the desk's three files:
          learn.json  last quarter's questions WITH the desk's answers
          check.json  more answered questions, to test a new version
          test.json   new questions (used only at the end, to score you)
Step 3. improve() (YOUR CODE) starts from INITIAL_INSTRUCTIONS, finds the
        analyst's mistakes on learn.json, asks an LLM to rewrite the
        instructions, keeps a new version only if it is better, and repeats.
Step 4. The provided code answers test.json with your best instructions,
        writes best_instructions.txt, history.csv and results.csv, and
        prints your score.

You write the part marked ### YOUR CODE HERE. You may also change
INITIAL_INSTRUCTIONS and answer(). Everything below the line
"Everything below is provided" is ready to use: read it to see what the
helpers do.

Grading: we run YOUR improve() on a DIFFERENT desk whose house style is not
the same as this desk's. Rules you copy from this desk's answers will not
help there: only a loop that really learns will.
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import math
import operator
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

MODEL_NAME = "deepseek-v4-flash"
MAX_ROUNDS = 5      # improve() may rewrite the instructions at most this often
MAX_CALLS = 1500    # model calls improve() may make (about US$0.40)
WORKERS = 16        # questions answered at the same time

# The analyst's first instructions. Neutral financial-table reading guidance
# only — no desk-specific house style is written here.
INITIAL_INSTRUCTIONS = (
    "You are an analyst at an equity research desk answering questions about a "
    "company's annual report table and notes.\n"
    "- Read table column headers carefully: years may appear left-to-right in "
    "descending order (e.g. 2019 | 2018 | 2017) or ascending order. Match every "
    "number to the exact line item and year requested.\n"
    "- Numbers in parentheses like (125.4) are negative (-125.4).\n"
    "- Keep amounts in the table's own units (do not rescale unless required by "
    "a formula). Write percentages as plain numbers (12.5 for 12.5%).\n"
    "- Never round intermediate or final results."
)

# PAL-enabled reply format: asks for extracted values + arithmetic formula
# evaluated deterministically by calc(), while keeping a numeric fallback.
ANSWER_FORMAT = """
Reply with a single JSON object ONLY (no extra text or markdown):
{"values": "<brief note of exact numbers & years extracted>", "formula": "<arithmetic expression using only numbers and + - * / ** ( ) abs()>", "answer": <a number>}
Rules for your JSON reply:
- Put the exact numerical calculation in "formula" so a Python calculator can evaluate it (example: "(110 - 102) / 102 * 100").
- Use ** for powers (not ^). Do NOT include $, %, commas, or variable names inside "formula".
- Do NOT use round() in "formula" and do NOT round "answer" to fewer than 4 decimals.
- Give amounts in the units of the table and percentages as a plain number (12.5 means 12.5%)."""


# ---------------------------------------------------------------------------
# Helpers for answer() and improve() (all placed above the provided section)
# ---------------------------------------------------------------------------

_OPTIMIZER_SYSTEM = """You are a senior equity-research prompt optimizer.
Your job is to infer a research desk's unwritten HOUSE STYLE from examples of
questions where a junior LLM analyst got the wrong numeric answer, and rewrite
the analyst's instructions so the analyst follows the desk's exact conventions.

CRITICAL REQUIREMENTS:
1. Reverse-engineer the exact mathematical formula for EVERY question type that
   has errors. Check your inferred formula numerically against ALL shown
   mistakes of that type before finalizing it.
2. Pay close attention to subtle conventions that vary across desks:
   - Whether a "change" or "by how much" question wants an absolute difference
     or a percentage change.
   - Sign conventions (especially when a question asks "decrease" / "decline" or
     when values drop: signed V2 - V1 vs positive magnitude V1 - V2 or abs).
   - Multi-year "growth" conventions: total % change, simple average annual %
     change, or compound annual growth rate (CAGR) using the actual span of
     years n = (end_year - start_year), NOT a hardcoded constant like 2.
   - "as a share of ... change" conventions: percentage-point difference
     (share2*100 - share1*100), basis points (*10000), decimal difference
     (share2 - share1), or relative % change in share.
   - "ratio" conventions: decimal ratio (A / B) vs percentage (A / B * 100).
   - "average" conventions: arithmetic mean, geometric mean, or weighted mean,
     and how many years are included.
   - Table conventions: column year order, parentheses for negatives, units.
3. Write GENERAL, reusable rules organized by question wording pattern. NEVER
   mention specific company names, specific report IDs, or specific numbers from
   the training examples.
4. PRESERVE rules for question types that are ALREADY scoring highly (do not
   break what already works!).
5. NEVER add any rounding rule (such as "round to 1 decimal" or "round to 2
   decimals"). Explicitly instruct the analyst NOT to round any intermediate or
   final values.
6. Output format:
   First, think through the math inside <analysis>...</analysis> tags.
   Then, output the complete replacement instructions inside
   <instructions>...</instructions> tags (about 200-450 words, clear, concise,
   directly usable as the analyst's system prompt, with exact algebraic formulas
   using generic symbols like V_start, V_end, Y_start, Y_end, A, B)."""

_SAFE_TIME_BUDGET_SEC = 24 * 60   # stop cleanly well before the 30-min cap
_CANDIDATES_PER_ROUND = 2         # sample 2 rewrites per round when budget allows
_MINI_SCREEN_SIZE = 28            # stratified learn subset to screen candidates
_EARLY_STOP_CHECK = 98.5          # stop early when near-perfect on check & learn
_EARLY_STOP_LEARN = 98.5


def _extract_json_dict(text: str) -> dict[str, Any]:
    """Robustly extract a JSON dict from an LLM reply (handles code fences)."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return {}
    # Strip markdown code fences if present
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.I)
    parsed = parse_json(cleaned)
    if parsed:
        return parsed
    # Fallback: try matching individual {...} blocks from last to first
    for m in reversed(list(re.finditer(r"\{[^{}]*\}", cleaned, re.S))):
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            continue
    return {}


def _clean_formula(raw: Any) -> str:
    """Normalize an arithmetic formula string for calc()."""
    if not isinstance(raw, str):
        return ""
    s = raw.strip()
    if not s:
        return ""
    # If the model wrote "expr = result", keep only the LHS expression
    if "=" in s:
        s = s.split("=", 1)[0].strip()
    # Replace caret exponentiation and unicode math symbols
    s = (s.replace("^", "**")
          .replace("×", "*")
          .replace("÷", "/")
          .replace("−", "-")
          .replace("–", "-")
          .replace("$", "")
          .replace("%", ""))
    # Guard against accidental round(...) calls inserted by the model
    if re.search(r"\bround\s*\(", s):
        return ""
    return s.strip()


def _fallback_number(text: str) -> float | None:
    """Last-resort numeric extraction if JSON parsing failed completely."""
    m = re.search(r'"answer"\s*:\s*([+-]?\d[\d,]*(?:\.\d+)?)', str(text))
    if m:
        return to_float(m.group(1))
    return None


def _question_kind(question: str) -> str:
    """Classify a question into its generic wording category (desk-agnostic)."""
    q = str(question or "").strip().lower()
    if "as a share of" in q:
        return "share"
    if q.startswith("by how much"):
        if any(w in q for w in ("decrease", "decline", "drop", "fall", "reduce")):
            return "by_how_much_decrease"
        return "by_how_much_increase"
    if "growth in" in q or "grow" in q:
        return "growth"
    if "change in" in q:
        return "change"
    if "average" in q:
        return "average"
    if "ratio of" in q:
        return "ratio"
    return "other"


def _coarse_kind(question: str) -> str:
    """Coarser 6-category label matching the problem taxonomy."""
    k = _question_kind(question)
    if k.startswith("by_how_much"):
        return "by_how_much"
    return k


def _group_rows(rows: list[dict]) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for row in rows:
        groups.setdefault(_question_kind(row["question"]), []).append(row)
    return groups


def _format_kind_summary(rows: list[dict]) -> str:
    """Summarize learn accuracy broken down by question type."""
    by_coarse: dict[str, list[dict]] = {}
    for r in rows:
        by_coarse.setdefault(_coarse_kind(r["question"]), []).append(r)
    lines = []
    for kind in sorted(by_coarse):
        grp = by_coarse[kind]
        ok = sum(r["correct"] for r in grp)
        total = len(grp)
        acc = 100.0 * ok / max(total, 1)
        lines.append(f"- {kind}: {ok}/{total} correct ({acc:.1f}%)")
    return "\n".join(lines)


def _select_stratified_mistakes(
    rows: list[dict], max_mistakes: int = 18, seed: int = 0
) -> list[dict]:
    """Select diverse mistakes covering every failing question subtype."""
    rng = random.Random(seed)
    groups = _group_rows(rows)
    wrong_by_kind: dict[str, list[dict]] = {}
    for kind, grp in groups.items():
        wrongs = [r for r in grp if r["correct"] == 0]
        if wrongs:
            # Prefer examples with both negative and positive answers when available
            pos = [r for r in wrongs if (r["correct_answer"] or 0) >= 0]
            neg = [r for r in wrongs if (r["correct_answer"] or 0) < 0]
            rng.shuffle(pos)
            rng.shuffle(neg)
            interleaved: list[dict] = []
            while pos or neg:
                if pos:
                    interleaved.append(pos.pop())
                if neg:
                    interleaved.append(neg.pop())
            wrong_by_kind[kind] = interleaved

    if not wrong_by_kind:
        return []

    selected: list[dict] = []
    # Sort kinds by number of errors descending so worst failure modes come first
    kinds_order = sorted(
        wrong_by_kind.keys(), key=lambda k: len(wrong_by_kind[k]), reverse=True
    )
    # Round-robin across failing kinds up to max_mistakes
    idx = 0
    while len(selected) < max_mistakes:
        added_any = False
        for k in kinds_order:
            bucket = wrong_by_kind[k]
            if idx < len(bucket) and len(selected) < max_mistakes:
                selected.append(bucket[idx])
                added_any = True
        if not added_any:
            break
        idx += 1
    return selected


def _select_correct_anchors(rows: list[dict], max_anchors: int = 4) -> list[dict]:
    """Pick 1 correct example from each already-strong question category."""
    by_coarse: dict[str, list[dict]] = {}
    for r in rows:
        by_coarse.setdefault(_coarse_kind(r["question"]), []).append(r)
    anchors: list[dict] = []
    for kind in sorted(by_coarse):
        grp = by_coarse[kind]
        acc = sum(r["correct"] for r in grp) / max(len(grp), 1)
        if acc >= 0.85:
            rights = [r for r in grp if r["correct"] == 1]
            if rights:
                anchors.append(rights[0])
        if len(anchors) >= max_anchors:
            break
    return anchors


def _build_mini_screen(
    learn: list[dict], learn_rows: list[dict], size: int, seed: int
) -> list[dict]:
    """Build a balanced subset of learn items (mostly current errors + some correct)."""
    if len(learn) <= size:
        return list(learn)
    id_to_item = {item["id"]: item for item in learn}
    wrong_rows = _select_stratified_mistakes(
        learn_rows, max_mistakes=max(1, int(size * 0.7)), seed=seed
    )
    chosen_ids = {r["id"] for r in wrong_rows}
    chosen = [id_to_item[r["id"]] for r in wrong_rows if r["id"] in id_to_item]

    # Fill the remaining slots with stratified currently-correct items to catch regressions
    right_by_kind: dict[str, list[dict]] = {}
    for r in learn_rows:
        if r["correct"] == 1 and r["id"] not in chosen_ids:
            right_by_kind.setdefault(_coarse_kind(r["question"]), []).append(r)
    rng = random.Random(seed + 101)
    for bucket in right_by_kind.values():
        rng.shuffle(bucket)
    kinds = sorted(right_by_kind.keys())
    idx = 0
    while len(chosen) < size:
        added = False
        for k in kinds:
            if idx < len(right_by_kind[k]) and len(chosen) < size:
                rid = right_by_kind[k][idx]["id"]
                if rid in id_to_item and rid not in chosen_ids:
                    chosen_ids.add(rid)
                    chosen.append(id_to_item[rid])
                    added = True
        if not added:
            break
        idx += 1
    return chosen


def _parse_new_instructions(reply: str) -> str:
    """Extract clean instructions from <instructions>...</instructions>."""
    text = str(reply or "").strip()
    if not text:
        return ""
    m = re.search(r"<instructions>(.*?)</instructions>", text, re.S | re.I)
    if m:
        inst = m.group(1).strip()
    else:
        # Remove any <analysis> block if tags were only partially produced
        inst = re.sub(r"<analysis>.*?</analysis>", "", text, flags=re.S | re.I).strip()
        inst = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", inst).strip()
    return inst


def _build_optimizer_prompt(
    current_instructions: str,
    learn_acc: float,
    learn_rows: list[dict],
    best_check: float,
    past_rejections: list[str],
    candidate_idx: int,
    round_num: int,
) -> str:
    mistakes = _select_stratified_mistakes(
        learn_rows, max_mistakes=18, seed=round_num * 31 + candidate_idx * 7
    )
    anchors = _select_correct_anchors(learn_rows, max_anchors=4)
    summary = _format_kind_summary(learn_rows)

    parts = [
        f"CURRENT INSTRUCTIONS (learn accuracy: {learn_acc:.1f}%, check accuracy: {best_check:.1f}%):",
        current_instructions,
        "",
        "ACCURACY BY QUESTION TYPE ON LEARN SET:",
        summary,
        "",
        f"REPRESENTATIVE MISTAKES ({len(mistakes)} shown across failing question types):",
        "\n\n".join(mistake_text(r) for r in mistakes),
    ]
    if anchors:
        anchor_lines = [
            f"- [{_coarse_kind(r['question'])}] Q: {r['question']} | "
            f"Analyst={r['model_answer']} | Desk={r['correct_answer']} (CORRECT)"
            for r in anchors
        ]
        parts.extend([
            "",
            "ALREADY-WORKING QUESTION TYPES (keep these conventions intact!):",
            "\n".join(anchor_lines),
        ])
    if past_rejections:
        parts.extend([
            "",
            "PREVIOUS REJECTED ATTEMPTS (avoid repeating regressions):",
            "\n".join(past_rejections[-3:]),
        ])

    if candidate_idx == 0:
        parts.extend([
            "",
            "TASK: Carefully verify each failing question type's exact formula from the "
            "tables and desk answers above, fix all remaining errors while preserving "
            "working rules, and output the improved instructions inside "
            "<instructions>...</instructions>. Remember: NEVER instruct rounding.",
        ])
    else:
        parts.extend([
            "",
            "TASK: Take an alternative, ultra-clean hypothesis-testing approach. Re-check "
            "whether any subtle detail (year ordering, sign of decrease, multi-year span "
            "n = Y2 - Y1, percentage points vs relative %, decimal vs %, or parentheses "
            "negatives) explains the remaining mistakes. Output concise, unambiguous "
            "instructions inside <instructions>...</instructions>. NEVER instruct rounding.",
        ])
    return "\n".join(parts)


def answer(llm: Any, instructions: str, item: dict) -> float | None:
    """Answer ONE question with PAL (formula + calc()) in a single LLM call.

    ``item`` has "id", "report" (the table and the text) and "question".
    """
    reply = ask(
        llm,
        instructions + "\n" + ANSWER_FORMAT,
        item["report"] + "\n\nQUESTION: " + item["question"],
    )
    data = _extract_json_dict(reply)
    formula = _clean_formula(data.get("formula"))
    if formula:
        val = calc(formula)
        if val is not None and math.isfinite(val):
            return val
    ans = to_float(data.get("answer"))
    if ans is not None and math.isfinite(ans):
        return ans
    return _fallback_number(reply)


def improve(llm: Any, llm_creative: Any, learn: list[dict], check: list[dict],
            max_rounds: int = MAX_ROUNDS) -> tuple[str, list[dict]]:
    """Your self-improving loop. Return (best instructions, history).

    ``learn`` and ``check`` are lists of answered questions: each item has
    "id", "report", "question" and "answer" (the desk's correct number).

    Useful helpers (provided below):
        score(llm, instructions, items)  -> (accuracy %, rows), one row per
            question: "id", "question", "report", "model_answer",
            "correct_answer", "correct" (1 or 0)
        mistake_text(row)  -> one wrong row as text for the optimizer
        ask(llm, system, user)  -> the model's reply as text

    history: one dictionary per round, e.g.
        {"round": 1, "check_score": 71.0, "kept": True, "instructions": "..."}
    """
    ### YOUR CODE HERE
    t0 = time.time()
    n_learn = len(learn)
    n_check = len(check)
    call_limit = getattr(llm, "limit", MAX_CALLS)
    rounds_cap = min(max_rounds, MAX_ROUNDS)

    def remaining_calls() -> int:
        return max(0, call_limit - llm.calls())

    best = INITIAL_INSTRUCTIONS
    best_learn_acc, best_learn_rows = score(llm, best, learn)
    best_check, _ = score(llm, best, check)
    print(f"Round 0 (baseline): learn={best_learn_acc:.1f}%, "
          f"check={best_check:.1f}%  (calls={llm.calls()})")

    history: list[dict] = [{
        "round": 0,
        "check_score": round(best_check, 2),
        "best_check_score": round(best_check, 2),
        "kept": True,
        "calls": llm.calls(),
        "instructions": best,
    }]
    past_rejections: list[str] = []
    stale_rounds = 0

    for r in range(1, rounds_cap + 1):
        elapsed = time.time() - t0
        if elapsed >= _SAFE_TIME_BUDGET_SEC:
            print(f"Stopping before round {r}: time budget reached ({elapsed / 60:.1f} min).")
            break

        wrong_count = sum(1 for row in best_learn_rows if row["correct"] == 0)
        if (
            wrong_count == 0
            or best_check >= 99.5
            or (best_check >= _EARLY_STOP_CHECK and best_learn_acc >= _EARLY_STOP_LEARN)
        ):
            print(f"Early stop before round {r}: already near-perfect "
                  f"(learn={best_learn_acc:.1f}%, check={best_check:.1f}%).")
            break

        if remaining_calls() < n_check + 3:
            print(f"Stopping before round {r}: insufficient call budget ({remaining_calls()} left).")
            break

        # Decide whether we have budget to generate & screen 2 candidates
        mini_size = min(_MINI_SCREEN_SIZE, n_learn)
        can_multi = (
            _CANDIDATES_PER_ROUND > 1
            and remaining_calls() >= (_CANDIDATES_PER_ROUND * (mini_size + 1) + n_check + 10)
        )
        n_cands = _CANDIDATES_PER_ROUND if can_multi else 1

        candidates: list[str] = []
        for c_idx in range(n_cands):
            if remaining_calls() < n_check + 2:
                break
            prompt = _build_optimizer_prompt(
                current_instructions=best,
                learn_acc=best_learn_acc,
                learn_rows=best_learn_rows,
                best_check=best_check,
                past_rejections=past_rejections,
                candidate_idx=c_idx,
                round_num=r,
            )
            reply = ask(llm_creative, _OPTIMIZER_SYSTEM, prompt)
            parsed_inst = _parse_new_instructions(reply)
            if parsed_inst and parsed_inst != best:
                candidates.append(parsed_inst)

        if not candidates:
            print(f"Round {r}: optimizer produced no valid new instructions.")
            history.append({
                "round": r,
                "check_score": round(best_check, 2),
                "best_check_score": round(best_check, 2),
                "kept": False,
                "calls": llm.calls(),
                "instructions": "",
            })
            stale_rounds += 1
            continue

        # Screen multiple candidates on a stratified mini-subset of learn
        if len(candidates) > 1 and remaining_calls() >= len(candidates) * mini_size + n_check:
            mini_items = _build_mini_screen(learn, best_learn_rows, mini_size, seed=r * 17)
            best_cand = candidates[0]
            best_mini = -1.0
            for idx_c, cand in enumerate(candidates):
                m_acc, _ = score(llm, cand, mini_items)
                print(f"  Round {r} cand {idx_c + 1}/{len(candidates)} mini-learn={m_acc:.1f}%")
                if m_acc > best_mini:
                    best_mini = m_acc
                    best_cand = cand
            chosen_cand = best_cand
        else:
            chosen_cand = candidates[0]

        if remaining_calls() < n_check:
            print(f"Stopping in round {r}: not enough calls left to score check.")
            break

        cand_check, _ = score(llm, chosen_cand, check)

        # Adaptive keep-if-better margin: stricter early on to reject noise,
        # finer (+1 question) once already above 85% check accuracy.
        margin = 1.5 if best_check < 85.0 else 0.9
        kept = (cand_check - best_check) >= margin

        print(f"Round {r}: check {best_check:.1f}% -> {cand_check:.1f}% "
              f"({'KEPT' if kept else 'rejected'}, calls={llm.calls()})")

        if kept:
            best = chosen_cand
            best_check = cand_check
            stale_rounds = 0
            # Refresh learn mistakes only if another round remains and budget allows
            if r < rounds_cap and remaining_calls() >= n_learn + n_check + 5:
                best_learn_acc, best_learn_rows = score(llm, best, learn)
                print(f"  Refreshed learn accuracy: {best_learn_acc:.1f}% (calls={llm.calls()})")
        else:
            stale_rounds += 1
            past_rejections.append(
                f"- Round {r} rewrite scored {cand_check:.1f}% on check "
                f"(vs best {best_check:.1f}%) and was rejected."
            )

        history.append({
            "round": r,
            "check_score": round(cand_check, 2),
            "best_check_score": round(best_check, 2),
            "kept": kept,
            "calls": llm.calls(),
            "instructions": chosen_cand,
        })

        if stale_rounds >= 3 and best_check >= 92.0:
            print(f"Early stop after round {r}: plateaued at check={best_check:.1f}%.")
            break

    return best, history


# Everything below is provided. No edits are needed.


def load_env_file(path: Path = Path(".env")) -> None:
    """Load the simple KEY=VALUE entries used by this homework."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


class LimitedLLM:
    """A DeepSeek model that counts its calls and tokens.

    After ``limit`` calls it stops calling DeepSeek and returns an empty
    reply, so a loop that runs too long cannot cost a lot of money.
    Use it like the usual model: llm.invoke(messages) or
    llm.with_structured_output(MyClass).invoke(messages).
    """

    def __init__(self, model: Any, limit: int, counter: dict | None = None,
                 structured: bool = False):
        from langchain_core.callbacks import UsageMetadataCallbackHandler

        self._model = model
        self._structured = structured
        self.limit = limit
        self.counter = counter if counter is not None else {
            "calls": 0, "lock": threading.Lock(),
            "usage": UsageMetadataCallbackHandler()}

    def invoke(self, messages: Any, config: dict | None = None, **kwargs: Any):
        from langchain_core.messages import AIMessage

        with self.counter["lock"]:
            self.counter["calls"] += 1
            over = self.counter["calls"] > self.limit
        if over:
            return None if self._structured else AIMessage(content="")
        config = dict(config or {})
        config["callbacks"] = list(config.get("callbacks") or []) + [
            self.counter["usage"]]
        return self._model.invoke(messages, config=config, **kwargs)

    def with_structured_output(self, schema: Any, **kwargs: Any) -> "LimitedLLM":
        inner = self._model.with_structured_output(schema, **kwargs)
        return LimitedLLM(inner, self.limit, self.counter, structured=True)

    def calls(self) -> int:
        return min(self.counter["calls"], self.limit)

    def tokens(self) -> tuple[int, int]:
        meta = self.counter["usage"].usage_metadata.values()
        return (sum(m.get("input_tokens", 0) for m in meta),
                sum(m.get("output_tokens", 0) for m in meta))


def make_llms(limit: int) -> tuple[LimitedLLM, LimitedLLM]:
    """llm (temperature 0) does the work; llm_creative (0.8) rewrites.

    Both share one call counter and one limit.
    """
    from langchain_deepseek import ChatDeepSeek

    kw: dict[str, Any] = dict(model=os.environ.get("HW5_MODEL", MODEL_NAME),
                              timeout=60, max_retries=2)
    if os.environ.get("DEEPSEEK_API_BASE"):
        kw["api_base"] = os.environ["DEEPSEEK_API_BASE"]
    llm = LimitedLLM(ChatDeepSeek(temperature=0, **kw), limit)
    creative = LimitedLLM(ChatDeepSeek(temperature=0.8, **kw), limit, llm.counter)
    return llm, creative


def ask(llm: Any, system: str, user: str) -> str:
    """One call: a system message and a user message; returns the reply text."""
    try:
        reply = llm.invoke([("system", system), ("user", user)])
    except Exception as exc:  # a failed call counts as an empty reply
        print(f"  (model call failed: {str(exc)[:80]})")
        return ""
    return str(getattr(reply, "content", reply) or "")


def parse_json(text: str) -> dict:
    """The first {...} in the text as a dictionary ({} if there is none)."""
    match = re.search(r"\{.*\}", str(text), re.S)
    if not match:
        return {}
    try:
        value = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def to_float(value: Any) -> float | None:
    """12.5, '12.5', '12.5%', '$1,452.4', '(135)' -> a float; else None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("$", "").replace("%", "")
    negative = text.startswith("(") and text.endswith(")")
    try:
        number = float(text.strip("()"))
    except ValueError:
        return None
    return -number if negative else number


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow,
        ast.USub: operator.neg, ast.UAdd: operator.pos}


def calc(formula: str) -> float | None:
    """A safe calculator: + - * / ** ( ), round() and abs() on numbers.

    calc("(1496.5 - 1202.9) / 1202.9 * 100") -> 24.408...
    Returns None if the formula is not valid.
    """

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            right = ev(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("power too large")
            return _OPS[type(node.op)](ev(node.left), right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.operand))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in ("round", "abs") and not node.keywords):
            return {"round": round, "abs": abs}[node.func.id](*map(ev, node.args))
        raise ValueError("not allowed")

    try:
        text = re.sub(r"(?<=\d),(?=\d{3})", "", str(formula))  # 1,452.4 -> 1452.4
        return float(ev(ast.parse(text, mode="eval")))
    except Exception:
        return None


def is_correct(model_answer: float | None, correct_answer: float) -> int:
    """1 if within 0.5% of the correct number (or within 0.01), else 0."""
    if model_answer is None:
        return 0
    tolerance = max(0.005 * abs(correct_answer), 0.01)
    return int(abs(model_answer - correct_answer) <= tolerance)


def question_only(item: dict) -> dict:
    """The item without its answer: what answer() is allowed to see."""
    return {"id": item["id"], "report": item["report"], "question": item["question"]}


def score(llm: Any, instructions: str, items: list[dict],
          answer_fn: Any = None) -> tuple[float, list[dict]]:
    """Answer every item (WORKERS at a time); return (accuracy %, rows)."""
    answer_fn = answer_fn or answer

    def one(item: dict) -> float | None:
        try:
            return answer_fn(llm, instructions, question_only(item))
        except Exception as exc:
            print(f"  (answer() failed on {item['id']}: {str(exc)[:80]})")
            return None

    with ThreadPoolExecutor(WORKERS) as pool:
        answers = list(pool.map(one, items))
    rows = []
    for item, model_answer in zip(items, answers):
        rows.append({"id": item["id"], "question": item["question"],
                     "report": item["report"], "model_answer": model_answer,
                     "correct_answer": item["answer"],
                     "correct": is_correct(model_answer, item["answer"])})
    accuracy = 100 * sum(r["correct"] for r in rows) / max(len(rows), 1)
    return accuracy, rows


def mistake_text(row: dict) -> str:
    """One wrong answer as text, ready to paste into an optimizer prompt."""
    return (f"--- {row['id']}\n{row['report']}\n\nQUESTION: {row['question']}\n"
            f"ANALYST ANSWERED: {row['model_answer']}\n"
            f"CORRECT ANSWER: {row['correct_answer']}")


def load_desk(folder: Path) -> dict[str, Any]:
    """The desk's name and its learn, check and test questions."""
    desk = json.loads((folder / "desk.json").read_text(encoding="utf-8"))
    for name in ("learn", "check", "test"):
        desk[name] = json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
    return desk


def write_history(history: Any, path: Path) -> None:
    rows = [h for h in (history or []) if isinstance(h, dict)]
    keys = sorted({k for h in rows for k in h}, key=lambda k: (k == "instructions", k))
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=keys or ["round"])
        writer.writeheader()
        writer.writerows(rows)


def write_results(rows: list[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "question", "model_answer", "correct_answer", "correct"])
        for r in rows:
            writer.writerow([r["id"], r["question"], r["model_answer"],
                             r["correct_answer"], r["correct"]])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run FTEC5660 HW5 on one desk")
    parser.add_argument("--desk", required=True, type=Path,
                        help="folder with desk.json, learn.json, check.json, test.json")
    parser.add_argument("--rounds", type=int, default=MAX_ROUNDS,
                        help=f"rounds for improve() (at most {MAX_ROUNDS})")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    load_env_file()                                        # read the API key
    desk = load_desk(args.desk)                            # Step 2
    print(f"Desk: {desk['desk']}  learn {len(desk['learn'])}, "
          f"check {len(desk['check'])}, test {len(desk['test'])}")
    start = time.time()

    llm, creative = make_llms(MAX_CALLS)                   # Step 3: your loop
    instructions, history = improve(llm, creative, desk["learn"], desk["check"],
                                    min(args.rounds, MAX_ROUNDS))
    if not isinstance(instructions, str) or not instructions.strip():
        raise SystemExit("improve() must return the instructions as text")
    t_in, t_out = llm.tokens()
    print(f"improve(): {llm.calls()} model calls, {t_in:,} / {t_out:,} tokens"
          + ("  (call limit reached!)" if llm.calls() >= MAX_CALLS else ""))
    Path("best_instructions.txt").write_text(instructions, encoding="utf-8")
    write_history(history, Path("history.csv"))

    test_llm, _ = make_llms(5 * len(desk["test"]))         # Step 4: the test
    accuracy, rows = score(test_llm, instructions, desk["test"])
    write_results(rows, Path("results.csv"))
    minutes = (time.time() - start) / 60
    print(f"Wrote best_instructions.txt, history.csv, results.csv ({minutes:.1f} min).")
    print(f"Test score: {sum(r['correct'] for r in rows)}/{len(rows)} "
          f"({accuracy:.1f}%)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
