---
name: act-test-gap
description: Use when asked to find test gaps, check test coverage for an area, backfill tests for existing code, or thin out a test suite that has grown redundant. Ends with a risk-ranked list of the real gaps and, after approval, targeted tests rather than coverage percentages; thinning out ends with a proposal list.
---

# Find and close test gaps, or thin the suite out

Two modes. **Close gaps** (the default) finds areas without (sufficient) test coverage, prioritizes
them by risk, and closes them after approval. Coverage numbers only locate blind spots — reporting a
percentage as the result isn't the goal, and neither is a test for trivial code (getters, constants,
pass-through). **Thin out** (when asked to slim, deduplicate or speed up the suite) proposes which
tests can go; see the end of this file.

1. **Measure what exists.** Which areas have tests, which don't (`docs/project/testing.md`, a
   coverage report if one exists).
2. **Prioritize by risk**, not by percentage: money, auth/permissions, and data-loss-prone code
   first, then code changed often (`git log`), rarely touched code last.
3. **Propose the gap list before writing anything** — area, risk, reason. Standalone assignment:
   get the human's approval on which gaps to close; as a precondition inside `act-refactor`, that
   assignment's approval for the area is enough.
4. **Pick the seam** each test exercises before writing it, one interface per test — an
   implementation detail re-breaks on the next refactor, a seam doesn't.
5. **One behavior per test**, named for what the code should do, not what it happens to do, on the
   cheapest level that can show it; a test that already covers the behavior is extended instead of
   duplicated (`R-code-test-level`).
6. **Required checks green** with the existing suite (`docs/ai/config.md` § commands), then
   `act-commit`.

A test that only pins the implementation instead of the wanted behavior doesn't get written, even
if it turns a line green.

## Mode: thin out

Reads the suite (`docs/project/testing.md`, the test folders) and writes a proposal, nothing else:

1. **Duplicates.** Tests that check the same behavior through the same seam.
2. **Mergeable.** Tests of one flow on the same page with the same account, or variants of one
   check, that repeat an expensive setup and can become steps or parameters of one test.
3. **Covered cheaper.** An end-to-end test whose logic a unit or integration test already shows,
   where the end-to-end part adds only the wiring a representative test keeps; siblings that share
   one implementation beyond the one representative.
4. **The list.** Per entry: the test (`<path>:<line>`), which group above, what keeps the behavior
   covered afterwards (the test that stays, or the merged one), and the setup time it saves where
   known. Check the claim of coverage by reading the remaining test, not by its name.
5. **Approval.** The human approves entry by entry. Only what they approve is deleted or merged; that
   request is what makes the deletion allowed under `R-code-checks-intact`. Run the suite before and
   after: the approved changes leave it green, then `act-commit`.
