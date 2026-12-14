---
name: act-security
description: Use when the full or whole-project security check is due (every 90 days through docs/ai/recurring.md), when asked for a security check of the whole project, or when act-release calls it before tagging. Not for a single commit - the commit checks cover that.
---

# Full security check

Looks for committed secrets, vulnerable dependencies and insecure code, over the whole project or, when
`act-release` calls it, over what changed since a tag. Two scopes:

- **whole project** (default; the recurring run): every file the repository holds.
- **`since <ref>`**: only when `act-release` calls this skill; step 3 and the review cover the files changed since
  `<ref>`, the secret scan and the dependency scan stay whole-tree.

Nothing is installed unasked (`R-code-tools`); a tool that is missing is reported as "not run", never as clean.

1. **Secrets** - `python .act/scripts/security_secrets.py` (always the whole tree, whatever the scope). Exit 1: each
   line `<path>:<line> <kind>` is a finding; the value is never printed and never copied anywhere (`R-safe-no-secret-log`).
   Exit 4 (entries not scanned: too large, unreadable, a symlink, a submodule or nested repository, named in the
   output) and exit 5 (an unexpected error) are **not clean**: report them as an incomplete step. Only exit 0 with
   the last line `no secret found` is clean.
2. **Dependencies** - `python .act/scripts/security_scan.py --deps`. Exit 1 (an unaccepted critical or high finding, or
   an unreadable report) is not clean. A last line `scan incomplete -- no clean result` is not clean either, even with
   exit 0 (a tool failed or is missing): report that part as "not run" or incomplete, naming what the output names.
3. **Deep scan** — whole project: `python .act/scripts/security_deep.py --all --force`; scope `since <ref>`:
   `python .act/scripts/security_deep.py --since <ref>` (no `--force`: it runs only with `security-check: full`).
   Exit 3 means Semgrep is not installed: report the step as "not run" with the install hint the script prints, never
   as clean, and install nothing. Exit 4 means the run itself failed (timeout, unusable output, a Semgrep error):
   treat it like a finding.
4. **Review** — a security pass of the `reviewer` role: `Tier: elevated · Estimate: ~<n> min · ~<n> tkn fresh ·
   ~<n> tkn cache · Cap: <n>`, then `Write scope: none` on a line of its own, since the check reads that line only at a
   line start (`R-cost-delegate`). It gets the findings of steps 1 to 3. In the whole-project scope it also picks the
   security-sensitive places itself (entry points, input parsing, shell and SQL calls, authentication, file paths)
   and says what it did not cover; in the `since <ref>` scope it reads the changed files.
5. **Judge the findings.**
   - A finding of severity ERROR/high (any step) blocks until it is fixed or accepted with a reason in
     `docs/ai/local/security-accepted.md`: one line per accepted Semgrep finding, `<rule-id> <path>: <reason>` (advisory
     ids from the dependency check use their own line form, defined where that check lives). No code reads this
     file for a Semgrep finding — whoever runs this skill checks it by hand before treating a finding as accepted. A
     secret found in step 1 is accepted only through its own mark or list (`act:allow-secret`,
     `docs/ai/local/secret-accepted.md`). Under `act-release` this decides whether the tag may be set.
   - A lower-severity finding is no blocker: it is a checklist item; `act-release` lists it in the release notes
     (its step 5).
6. **Record** — the findings go into the journal; each open one becomes a backlog entry (`python
   .act/scripts/entries.py new backlog …`). A secret that was found also goes to the human at once as an inbox todo:
   rotating it is theirs to do. The todo names path and line, never the value.
7. **End of a whole-project run** (not `since <ref>`): `python .act/scripts/recurring.py done act-security` (sets the
   next due day in `docs/ai/recurring.md`; it says so and changes nothing when the project does not list the task).
   Also when findings remain open: the check ran, the backlog entries carry the rest. A step reported as "not run" is
   said in the journal entry, so the next run starts there.
