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

Use Python 3.10 or later. The following commands assume a Unix-like shell. Keep your API key in a local, untracked `.env` file.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# Set DEEPSEEK_API_KEY in .env before running the analyst.
python3 hw5.py --desk public_desk
python3 plot_results.py   # renders score_chart.svg and prints error breakdown
```

## Data source

The tables and their notes come from TAT-QA (Zhu et al., "TAT-QA: A Question
Answering Benchmark on a Hybrid of Tabular and Textual Content in Finance",
ACL 2021, <https://github.com/NExTplusplus/TAT-QA>), licence CC BY 4.0. The
questions and the desks' answers were written for this course.

---

## Homework 5 solution

### 1. How the loop works (Task 2)

```mermaid
flowchart TD
    Base["Score the initial instructions on learn and check"] --> Guard{"Another round allowed?"}
    Guard -->|No| Done["Return the best instructions and history"]
    Guard -->|Yes| Sample["Sample up to 18 mistakes and 4 correct examples from learn"]
    Sample --> Opt["Ask the optimizer for up to two rewrites"]
    Opt --> Valid{"How many usable rewrites?"}
    Valid -->|None| Skip["Log the failed attempt"]
    Skip --> Guard
    Valid -->|Two with budget| Screen["Compare on up to 28 learn questions"]
    Valid -->|One or limited budget| First["Use the first valid rewrite"]
    Screen --> Check["Score the selected rewrite on all 100 check questions"]
    First --> Check
    Check --> Keep{"Gain meets the required margin?"}
    Keep -->|Yes| Update["Keep the rewrite and refresh learn if another round fits"]
    Keep -->|No| Reject["Keep the old instructions and record the rejection"]
    Update --> Guard
    Reject --> Guard
    Done --> Test["Runner scores the final version on test"]
```

The loop starts with general table-reading instructions and scores them on `learn` and `check`. Each round, it samples up to 18 mistakes across question types, treating increases and decreases separately. It also includes up to four correct examples from categories scoring at least 85%, a score breakdown and recent rejection scores. The optimizer has to infer formulas from the tables and desk answers, preserve working rules and avoid rounding. When two rewrites are available and the budget allows, both answer the same 28 learning questions, including up to 19 current mistakes and enough correct examples to fill the remaining places. Only the winner goes to `check`, with ties going to the first rewrite. The required gain is 1.5 percentage points below 85% accuracy and 0.9 points thereafter. The loop allows at most five rounds and checks the 1,500-call budget and elapsed time before starting another round. It stops if 24 minutes have elapsed, if `learn` has no errors, if `check` reaches 99.5%, or if both reach 98.5%. After scoring a candidate, it also stops if three rounds have passed without an improvement and the best check score is at least 92%. For each question, `answer()` asks once for a formula and a numeric answer. It evaluates the cleaned formula with `calc()` and uses the numeric answer as a fallback.

---

### 2. Public desk results

![Check accuracy by round and final test accuracy](score_chart.svg)

| Round | Learn | Check | Gain on check | Kept | Cumulative calls |
| --- | ---: | ---: | ---: | :---: | ---: |
| 0 (baseline) | 45/80 | 56/100 | — | Yes | 180 |
| 1 | 78/80 | 91/100 | +35 points | Yes | 418 |
| 2 | 80/80 | 100/100 | +9 points | Yes | 656 |

The loop stopped before round 3. The final instructions answered **100 of 100 public test questions correctly**. The 656 calls in [history.csv](history.csv) cover `improve()` only. The runner made another 100 calls for the test. Learn counts and the total runtime of 4.1 minutes come from the run output.

| Question type | Correct on the [public test](results.csv) |
| --- | ---: |
| Average | 10/10 |
| By how much | 15/15 |
| Change | 25/25 |
| Growth | 20/20 |
| Ratio | 10/10 |
| Share | 20/20 |

---

### 3. What the analyst learned

The final entry in [history.csv](history.csv) matches [best_instructions.txt](best_instructions.txt).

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

**How the rules compare with the public desk**

| Wording | Rule in the final instructions | What the results establish |
| --- | --- | --- |
| Change | Signed percentage change using `abs(V_start)` as the base | Fits the examples. With a negative starting value, using the absolute value could reverse the sign compared with dividing by the signed value. |
| Growth | Compound annual growth rate over the actual year gap | The rule uses the year gap correctly. The fallback for a zero starting value still divides by zero, so this case needs a separate convention. |
| Share | Later share minus earlier share, in percentage points | This distinguishes a percentage-point change from a relative change in the share. T004 below illustrates the difference in precision. |
| By how much | Amount in table units, with a decrease measured as `V_start - V_end` | Round 2 changed the sign rule. All five decrease questions in the final test passed. |
| Average | Sum divided by the number of years requested | All ten test averages passed. |
| Ratio | A divided by B | The desk expects a decimal ratio. Multiplying by 100 would change the units. |

The instructions use `^` for powers and a typographic minus sign. `_clean_formula()` converts these to Python operators before evaluation. The final instructions explicitly prohibit rounding.

---

### 4. Error analysis

**A sign error in the first rewrite.** All 100 final predictions pass the supplied scorer, so there is no failed test item to report. A concrete problem with the earlier instructions shows up if I apply them to test question **T003**. Interest income fell from 1,826 in 2018 to 1,737 in 2019. The question asks by how much it decreased. Round 1's signed difference gives `1737 - 1826 = -89`. Round 2 reverses the subtraction for a decrease. The recorded final answer is `89`, which matches the desk.

The same distinction matters for L026, where diluted earnings per share fell from 0.37 to 0.35. The two decrease questions in `learn` and nine in `check` match the respective numbers of errors after round 1. That makes the sign rule a plausible explanation. The earlier predictions were not saved, so the calculation above reconstructs what the rule implies. Only the final test predictions are recorded in `results.csv`.

**How much precision matters.** The largest relative discrepancy was on T018, where the analyst gave `-0.0939251` and the desk gave `-0.0939` (about 0.0267% apart). The largest absolute discrepancy, on T084, was about 0.00004735. Both pass comfortably.

To check the risk of rounding, I rescored the saved predictions after rounding each final answer to one decimal place. This changes the result from **100/100 to 71/100**. For example, on T004 the share of Class B non-voting stock fell from about 78.40853% to 77.98589%. The full calculation gives `-0.42263675` percentage points. Reporting `-0.4` instead misses the desk's `-0.4226` by 0.0226, above the allowed 0.01. This is a sensitivity check on the existing output. It did not involve retraining or selecting instructions on the test set.

---

## Task 3: Reflection — Personal Guidelines for Human-AI Collaboration

### 1. What an Ideal Human-AI Partnership Looks Like
An ideal partnership between humans and AI is **complementary rather than substitutive**: AI serves as a tireless cognitive amplifier—drafting, exploring candidate hypotheses, executing structured verification, and surfacing patterns across large datasets—while humans remain the **architects of intent, values, and accountability**. In this homework, the division of labor made that clear: the optimizer LLM could rapidly test algebraic hypotheses across dozens of annual-report tables, while I used the assignment’s `learn`, `check` and `test` split to guard against data leakage and reduce the risk of overfitting. I also had to check for premature rounding and consider how well the loop might work on another desk.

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
- **Intellectual humility:** The homework handout (Section 3.1) reports that some rewrites lowered the check score by 30 percentage points. My own check scores rose from 56% to 91% to 100%. Even so, I’d want to test the next rewrite before calling it an improvement.
- **Responsibility and empathy:** Building tools that impact real financial or operational decisions reinforces that technical elegance means nothing without integrity, reliability, and care for the people affected by the outcome.

---

*Note: I used AI to help write the code, check the results and draft the report and reflection.*

[Download the reflection as a PDF](Reflection.pdf)
