# presubmission-review

**Version 0.1** · A Claude Code skill for a **pre-submission review of your own manuscript**. It finds what a journal reviewer is likely to raise before you submit, and it is built to avoid the known failure modes of AI reviewers.

> Principle: **AI verifies, the author judges.**

## Why

Recent evaluations, including a 2026 test of 15 language models on trial reports with planted errors, show that strong models catch mechanical errors (abstract vs results, inconsistent denominators, text vs table) far more reliably than human reviewers. They also show how AI reviewers fail:

- **Certain but immaterial nitpicks.** Being sure something is wrong is not the same as it mattering. Minor flaws get escalated into reasons to reject.
- **False alarms on clean manuscripts.** The more capable the model, the more it flags in papers with no errors (2–29%), often as boilerplate demands such as "conclusions not sufficiently supported" or "please report metric X".
- **Hallucinated literature** when not connected to a real database.
- **No sense of real-world constraints or novelty.** They penalise what cannot be changed (database size, unavailable data) and unconventional ideas.

This skill keeps the strengths and guards against the failures.

## How it works

1. **Collect materials.** Main text, supplement, **all table files**, journal rules, reporting guideline, registration or protocol, and source result files (CSV).
2. **Deterministic number checks** (`scripts/numcheck.py`):

   | Check | What it looks for |
   |---|---|
   | C1 | Point estimate outside its CI, or reversed CI |
   | C2 | CI vs P value or "significant" wording |
   | C3 | n/N (p%) that does not recompute |
   | C4 | Inconsistent implied denominators within a table column |
   | C5 | Abstract numbers missing from the body |
   | C6 | Result numbers not found in the source files (loose hint) |

3. **Three independent reviewer sub-agents**, run in parallel. None sees the others' comments or the script output:
   - **R1** methods and statistics;
   - **R2** clinical relevance and interpretation, checking claims about prior work against PubMed;
   - **R3** line-by-line consistency audit.
4. **A verifier sub-agent** removes false alarms: the quote must exist, the point must not already be addressed, and numbers are recomputed. Most importantly it applies a **materiality test**: "if left as is, would an editor's decision or a reader's conclusion change?" Certain-but-trivial points are demoted to a copyedit list. Checklist demands with no named problem are rejected. The main agent then traces any text-vs-table conflict to the source files to find the root cause.
5. **Report**, saved next to the manuscript; the manuscript itself is never modified:
   1. Issues that decide the review outcome (≤ 5)
   2. Factual errors that would mislead readers
   3. Minor issues (≤ 10, one line each)
   4. Decisions for the author, with options and trade-offs only
   5. Copyedit checklist
   - Appendix: rejected comments, script results, calibration

## Calibration (optional)

`scripts/seed_errors.py` plants known errors in a copy of a Markdown manuscript and writes an answer key. Running the full review on that copy measures **sensitivity**. False alarms and "true but not worth changing" rates come from the author marking the report on the original manuscript. See [`references/calibration.md`](references/calibration.md).

The first run on a database methods paper: script 3/7, the three reviewers 6/7, 7/7 and 7/7, 7/7 combined. A second reviewer round found further real issues the first had missed. For important submissions, two rounds are worth the cost.

## Installation

```bash
git clone https://github.com/shaou77/presubmission-review ~/.claude/skills/presubmission-review
```

Requirements: Python 3. `.docx` input needs `python-docx` (`pip install python-docx`). Literature checks use a PubMed tool if one is connected.

Then ask Claude Code for a "pre-submission review" or "mock review" of your manuscript.

## Files

| File | Purpose |
|---|---|
| `SKILL.md` | Workflow (in Chinese) |
| `references/reviewers.md` | Reviewer and verifier prompts (in English) |
| `references/calibration.md` | How to calibrate with planted errors |
| `scripts/numcheck.py` | Deterministic number checks |
| `scripts/seed_errors.py` | Planting errors for calibration |

## Limits

- The output is an internal pre-submission check, not a peer review. Decisions about novelty, scope and extra analyses stay with the authors.
- Expect several sub-agents per run, which uses a substantial amount of model quota.
- `seed_errors.py` supports Markdown only.

## License

MIT
