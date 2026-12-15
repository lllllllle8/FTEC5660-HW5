# FTEC5660 Homework 5: A Self-Improving Analyst

An equity research desk answers questions about company annual reports in its
own **house style**. For example, it may always answer "the change in revenue"
as a percentage, or "growth over three years" as an average per year. The
house style is **not written down anywhere**. New analysts learn it by being
corrected.

In this homework your LLM analyst learns the house style the same way. You
build a **self-improving loop** (Pattern 16, Learning and Adaptation; Tutorial
11, Part 3):

```
   instructions ──► answer last quarter's questions ──► compare with the desk
        ▲                                                       │
        │ keep the new version only if it scores better         ▼
   new instructions ◄────────── an optimizer LLM reads the mistakes
```

**We grade your loop, not your instructions.** Task 1 runs your `improve()`
on a different desk (also a research desk, with the same kinds of questions)
whose house style is different. Rules you copy by hand from this desk's
answers will not help there: only a loop that really learns will.

## Setup & Usage

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
echo "DEEPSEEK_API_KEY=your_key_here" > .env
python3 hw5.py --desk public_desk
python3 plot_results.py   # renders score_chart.svg and prints error breakdown
```

---

## Homework 5 solution

### 1. Self-Improving Loop Architecture & Design (Task 2)

```mermaid
flowchart TD
    Start["INITIAL_INSTRUCTIONS (Desk-agnostic table-reading rules)"] --> R0["Round 0 Baseline: score on learn (80) & check (100)"]
    R0 --> Guard{"Stop Check? (round > 5, 0 mistakes, check >= 99.5%, both >= 98.5%, budget or 24-min cap)"}
    Guard -- Yes --> Done["Return best_instructions & history, then evaluate on test.json"]
    Guard -- No --> Strat["Stratified Mistake Sampling across failing subtypes + accuracy summary + working anchors + rejected history"]
    Strat --> Opt["Optimizer LLM (llm_creative, temp=0.8): 2-step analysis then instructions, sample up to 2 candidates"]
    Opt --> Screen["Fast Mini-Screen on balanced learn subset (28 items: 70% errors + 30% correct regression guard)"]
    Screen --> Check["Evaluate winning candidate on full check.json (100 items) via PAL answer() + calc()"]
    Check --> Keep{"check_new - check_best >= margin? (1.5% if best below 85%, else 0.9%)"}
    Keep -- Yes --> Update["Update best_instructions & best_check; refresh learn mistakes if next round remains"]
    Keep -- No --> Reject["Discard candidate & log rejection feedback for next round"]
    Update --> Guard
    Reject --> Guard
```

**How the loop works.** Starting from desk-agnostic `INITIAL_INSTRUCTIONS` (which only cover neutral table hygiene such as column year ordering, parenthetical negatives, and no rounding), `improve()` first evaluates the baseline on both `learn.json` (80 questions) and `check.json` (100 questions). In each of up to 5 rounds, mistakes on `learn.json` are grouped by generic wording category (`change`, `growth`, `share`, `by_how_much` split into increase vs. decrease, `average`, `ratio`) so the optimizer sees a stratified sample of up to 18 errors covering every failing subtype (interleaving positive and negative targets), alongside a per-category accuracy summary, 1 correct anchor per already-strong category (to prevent regressions), and a brief log of prior rejected rewrites. The optimizer (`llm_creative`, temperature 0.8) performs explicit mathematical reverse-engineering inside `<analysis>` tags before emitting clean, general algebraic rules inside `<instructions>` tags, with strict prohibitions against company-specific rules and rounding. When call budget allows, two candidates are sampled per round and cheaply pre-screened on a 28-question stratified subset of `learn.json` (70% current errors, 30% currently-correct regression checks) so only the stronger candidate spends 100 calls on `check.json`. A candidate is kept only if its `check.json` accuracy improves by at least an adaptive margin (`+1.5%` when below 85% to filter single-question noise; `+0.9%` at or above 85% to retain genuine edge-case fixes); if rejected, `learn.json` is not re-scored, saving 80 calls. The loop stops early if no `learn` mistakes remain, if `check` reaches `>= 99.5%`, if both `learn` and `check` reach `>= 98.5%`, if it plateaus for 3 consecutive rounds above `92%`, or before approaching the 1,500-call or 24-minute safety limit. Finally, `answer()` uses single-call Program-Aided Language modeling (PAL): the analyst outputs extracted numbers plus an exact arithmetic `"formula"` evaluated deterministically by `calc()` (normalizing `^` and Unicode math operators, blocking `round()`, and falling back to `"answer"`), eliminating mental-arithmetic and premature-rounding errors at zero extra call cost.

---

### 2. Check Score per Round & Test Score

![Check Score per Round vs Test Accuracy](score_chart.svg)

| Round | Learn Accuracy (%) | Candidate Check (%) | Best Check (%) | Kept? | Cumulative Calls | Notes |
| :---: | :---: | :---: | :---: | :---: | :---: | --- |
| 0 (Baseline) | 56.2% (45/80) | 56.0% | 56.0% | True | 180 | Plain desk-agnostic `INITIAL_INSTRUCTIONS` |
| 1 | 97.5% (78/80) | 91.0% | 91.0% | True | 418 | Both candidates scored 92.9% on 28-item mini-screen; learned 5 of 6 conventions (`+35.0%` on check) |
| 2 | 100.0% (80/80) | 100.0% | 100.0% | True | 656 | Both candidates scored 100.0% on mini-screen; fixed `"decrease"` sign convention (`+9.0%` on check) |

*Early stop triggered cleanly before Round 3 because both `learn` (`100.0%`) and `check` (`100.0%`) reached zero remaining errors.*

- **Final `test.json` score:** **100/100 (100.0%)**
- **Total `improve()` calls, tokens & runtime:** **656 / 1,500 calls** (`799,183` input / `303,667` output tokens), **4.1 min** end-to-end (including `test.json`)

**Held-out `test.json` accuracy by question kind (`results.csv`):**

| Question Kind | Correct | Total | Accuracy |
| --- | :---: | :---: | :---: |
| `average` | 10 | 10 | 100.0% |
| `by_how_much` | 15 | 15 | 100.0% |
| `change` | 25 | 25 | 100.0% |
| `growth` | 20 | 20 | 100.0% |
| `ratio` | 10 | 10 | 100.0% |
| `share` | 20 | 20 | 100.0% |
| **Total** | **100** | **100** | **100.0%** |

---

### 3. Analysis of Final `best_instructions.txt`

```text
You are an analyst at an equity research desk answering questions about a company's annual report tables and notes.
- Read table column headers carefully: years may appear left-to-right in descending order (e.g. 2019 | 2018 | 2017) or ascending order. Match every number to the exact line item and year requested.
- Numbers in parentheses like (125.4) are negative (-125.4).
- Keep amounts in the table's own units (do not rescale unless a formula requires it). Write percentages as plain numbers (12.5 for 12.5%).
- Never round any intermediate or final value.
- Always orient calculations from the earlier year to the later year: let V_start be the value in the earlier year named in the question and V_end the value in the later year, regardless of the table's column order. Let n = (end year − start year), the actual numeric year gap.

Apply these exact conventions by question wording:

1. "change in X from Y1 to Y2" / "how did X change from Y1 to Y2" (single line item, one-year or multi-year):
   Percent change with the earlier year as base: (V_end − V_start) / |V_start| * 100. Signed: positive if V_end > V_start, negative if V_end < V_start. Do NOT report the absolute dollar difference.

2. "growth in X from Y1 to Y2":
   Compound annual growth rate: ((V_end / V_start) ^ (1 / n) − 1) * 100, using n = (Y2 − Y1) as the actual number of years — never a hardcoded count, and never the total multi-year percent change. If either endpoint is zero or negative so the root is undefined, fall back to the signed simple percent change (V_end − V_start) / |V_start| * 100.

3. "by how much did X increase/decrease/decline from Y1 to Y2":
   Report the movement in the direction the question names, using the table's units, as a positive magnitude when the named movement actually occurred:
   - "decrease"/"decline": V_start − V_end (so a fall from 37 to 35 is reported as 2, NOT −2).
   - "increase"/"grow": V_end − V_start.
   - neutral "by how much did X change": signed difference V_end − V_start.
   Never flip the sign to negative simply because the underlying series declined; the sign must follow the wording of the question (a decrease is reported as a positive number).

4. "How did X as a share of Y change from Y1 to Y2":
   Percentage-point difference: (X_end / Y_end * 100) − (X_start / Y_start * 100). Never the relative percent change in the share.

5. "What was the ratio of A to B":
   Decimal ratio A / B (not multiplied by 100).

6. "What was the average ... over Y1 and Y2 (or over the listed years)":
   Arithmetic mean of the annual values, dividing by the number of years included.
```

**Comparison against Harbour Equity Research's house style:**

| Question Kind | Harbour Desk's True House Style | Learned by Loop? | Subtle Issues / Critical Audit |
| --- | --- | :---: | --- |
| `change` | Signed percentage change: `(V_end - V_start) / V_start * 100` | **Yes (Round 1)** | Uses `|V_start|` in the denominator. On Harbour Desk all `change` denominators are positive so this matches 100%, though on a desk with negative starting bases (e.g., net loss to profit) `|V_start|` vs. `V_start` is a sign-convention edge case worth watching. |
| `growth` | Multi-year CAGR in %: `((V_end / V_start) ** (1 / (Y_end - Y_start)) - 1) * 100` | **Yes (Round 1)** | Correctly uses dynamic `n = Y2 - Y1` (never hardcoded `2`). Minor syntax nuance: writes `^` and Unicode `−` instead of Python `**` and `-`, which would break raw `calc()` if not for `_clean_formula()` normalizing both operators automatically. |
| `share` | Signed percentage-point change: `(X_end/Y_end - X_start/Y_start) * 100` | **Yes (Round 1)** | Cleanly distinguishes percentage points from relative % change in share. |
| `by how much` | Absolute change in table units; positive magnitude for `"decrease"` (`V_start - V_end`) and `"increase"` (`V_end - V_start`) | **Yes (Round 2)** | In Round 1 the optimizer wrote `V_end - V_start` (negating decreases), which caused all 2 remaining `learn` errors and all 9 `check` errors. Round 2 isolated and fixed this rule cleanly. Minor stylistic flaw: the parenthetical example `(so a fall from 37 to 35 is reported as 2, NOT −2)` faintly echoes the digits of `L026` (`$0.37` to `$0.35`), though generalized as a pure numeric illustration with no company or report reference. |
| `average` | Simple arithmetic mean in table units | **Yes (Preserved)** | Already correct at baseline; preserved with zero regression thanks to correct-category anchors. |
| `ratio` | Decimal ratio `A / B` (not multiplied by 100) | **Yes (Preserved)** | Preserved with zero regression. |
| **Rounding audit** | Never round (tolerance is `0.5%` or `0.01`) | **Clean** | The only occurrence of "round" in `best_instructions.txt` is `- Never round any intermediate or final value.` — zero premature rounding rules injected. |

---

### 4. Error & Edge-Case Analysis (`test.json` & Intermediate Loop Mistake)

Our final `best_instructions.txt` achieved **100/100 (100.0%) on `test.json` — zero remaining mistakes** in `results.csv`. To thoroughly inspect model behavior and failure modes, we examine both **(a) the largest numerical discrepancy remaining on `test.json`** and **(b) the most informative mistake our loop made before convergence (Round 1 -> Round 2)**:

1. **Largest residual across all 100 `test.json` items (`results.csv`) — `T018` (Correct, 0.0267% diff):**
   - **Question:** *"How did Contingent rentals as a share of Total rent expense change from 2017 to 2018?"*
   - **Table values:** Contingent rentals = `2,419` (2017), `2,221` (2018); Total rent expense = `188,115` (2017), `186,327` (2018) (columns ordered descending `2019 | 2018 | 2017`).
   - **Analyst Answer vs. Desk Answer:** `-0.09392510495878859` vs. `-0.0939` (passed with `0.0267%` relative / `0.000025` absolute difference).
   - **Why this matters:** Every one of the 100 `test.json` answers matches the desk's exact formula to all 4 decimal places; the tiny `0.000025` residual comes solely from the desk storing ground truth rounded to 4 decimals while `calc()` keeps full floating-point precision. Notably, `T018` illustrates why prohibiting rounding is essential: `2017` share is `1.2859%` and `2018` share is `1.1920%`; an analyst that rounded intermediate shares to 1 decimal (`1.2 - 1.3 = -0.1`) would introduce a `6.5%` relative error (`0.0061` absolute) and risk failing small-magnitude share questions.

2. **Key intermediate mistake resolved by the loop (Round 1 -> Round 2) — `L026` / `check.json` decrease questions:**
   - **Representative Question (`L026`):** *"By how much did Net income per share—diluted decrease from 2018 to 2019?"* (`2018 = $0.37`, `2019 = $0.35`, columns descending `2019 | 2018`).
   - **Round 1 Behavior vs. Desk Answer:** Round 1's learned Rule 3 defined `"by how much did X increase/decrease"` as `V_end - V_start` (*"a decline is negative"*), causing the analyst to output `-0.02` instead of Harbour Desk's `0.02`. That single sign-convention error accounted for **100% of Round 1's remaining errors** — both remaining mistakes on `learn.json` (`L026` and `L049`, `78/80 = 97.5%`) and all 9 mistakes on `check.json` (`C003`, `C005`, `C028`, `C040`, `C049`, `C052`, `C083`, `C091`, `C093`, `91/100 = 91.0%`).
   - **Why it happened & how the loop fixed it:** In Round 1, the optimizer had to learn 5 different conventions simultaneously from 35 mixed baseline errors (only 2 of which were `"decrease"` questions), so it over-generalized the signed `V_end - V_start` convention across both `"increase"` and `"decrease"`. Once Round 1 resolved the other 5 categories, Round 2's refreshed `learn.json` mistake set contained *only* `L026` and `L049`, letting the optimizer focus cleanly on the `"decrease"` sign rule (`V_start - V_end`) without disturbing the working rules—lifting `check.json` from `91.0%` to `100.0%` and solving all 5 `"decrease"` questions on `test.json` (e.g., `T003`).

---

## Task 3: Reflection — Personal Guidelines for Human-AI Collaboration

### 1. What an Ideal Human-AI Partnership Looks Like
An ideal partnership between humans and AI is **complementary rather than substitutive**: AI serves as a tireless cognitive amplifier—drafting, exploring candidate hypotheses, executing structured verification, and surfacing patterns across large datasets—while humans remain the **architects of intent, values, and accountability**. In this homework, the division of labor made that clear: the optimizer LLM could rapidly test algebraic hypotheses across dozens of annual-report tables, yet it was the human designer who defined the evaluation split (`learn` vs. `check` vs. `test`), prevented data leakage and overfitting, guarded against premature rounding, and took responsibility for whether the system generalizes safely to unseen desks.

Five principles guide my own collaboration with AI:
1. **Human-owned objectives and ethics:** Never delegate goal-setting, stakeholder judgment, or final sign-off to an agent.
2. **Verify, don't blindly trust:** Treat every AI output as a hypothesis to be checked against deterministic tools (like `calc()`), ground-truth data, or independent reasoning.
3. **Explicit boundaries and guardrails:** Constrain cost, scope, and failure modes up front (budget caps, rollback via keep-if-better, and auditability of learned rules).
4. **Transparency over black boxes:** Prefer interpretable artifacts—written rules, structured logs, and inspectable code—over opaque prompts that cannot be reviewed or challenged.
5. **Continuous reflection:** Log mistakes—both the AI's and my own—and turn recurring lessons into durable habits.

### 2. Balancing AI Reliance with Developing My Own Intelligence, Creativity, and Judgment
The real risk of ubiquitous AI is not that AI becomes too capable, but that humans stop exercising the cognitive muscles that build judgment. To stay sharp while using AI daily, I follow a **"Think First, Delegate Second, Critique Third"** workflow:
- **Think First:** Before prompting an AI on a hard problem, I write down my own mental model, key constraints, and at least one concrete approach. If I cannot state the problem clearly myself, I am not ready to delegate it.
- **Keep Core Skills Unassisted:** I deliberately practice core framing, financial/mathematical intuition, and critical reading without AI shortcuts, using AI to stress-test my reasoning rather than replace it.
- **Audit the Edges:** True expertise shows up in edge cases—a reversed column order, a 4-year CAGR span, or a sign convention on a "decrease" question. Checking where AI fails trains sharper judgment than passively accepting where it succeeds.

### 3. Ensuring AI Expands Human Potential, Agency, and Freedom
AI expands human agency only when it **reduces drudgery while widening our space of choices**, rather than nudging us into passive conformity. Practically, this means:
- Using AI to automate repetitive execution (data cleaning, boilerplate, routine checks) so human time is reinvested in deeper inquiry, original framing, and meaningful human relationships.
- Preserving **human-in-the-loop override** and inspectable reasoning so users can understand *why* an AI recommended an action and freely reject or modify it.
- Designing systems that adapt to human standards—just as an analyst learns a desk's conventions—rather than forcing humans to flatten their creativity into generic, one-size-fits-all templates.

### 4. How Building AI Agents Transforms Me into a Better Person
Surprisingly, building self-improving AI agents is a mirror for personal growth. Designing this loop taught me four habits that apply directly to my own life:
- **Clarity of thought:** An agent can only follow rules as clear as my own thinking; debugging vague prompts forces me to eliminate vagueness in how I communicate with people.
- **Feedback without ego:** A self-improving loop treats mistakes as high-signal data, not personal failure—and keeps changes only when evidence proves they work. Adopting that mindset makes me calmer, more objective, and faster to learn from criticism.
- **Intellectual humility:** Seeing how easily a confident rewrite can drop accuracy by 30 points is a vivid reminder that good intentions do not guarantee good outcomes; real progress requires testing assumptions against reality.
- **Responsibility and empathy:** Building tools that impact real financial or operational decisions reinforces that technical elegance means nothing without integrity, reliability, and care for the people affected by the outcome.

---

*Note: AI assistance was used to help structure the code architecture, verify edge cases, and refine the documentation; all design decisions, verification, and final reflections were reviewed and owned by the author.*
