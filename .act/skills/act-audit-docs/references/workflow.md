# act-audit-docs as a workflow script

Claude Code only (its `Workflow` tool), and only when the human asks for the workflow variant in so many
words: the script starts many workers at once, and that is the human's call — naming the skill is not
such a request. The script is `workflow.js.txt` beside `SKILL.md`; the project copy lies at
`.claude/skills/act-audit-docs/workflow.js.txt`, and a project override at
`docs/ai/local/skills/act-audit-docs/workflow.js.txt` wins, as for any skill file.

1. Step 1 of the skill stays with you: `git status`, `git diff --stat -- docs/project`, and so do parts a to c of
   step 2: the script reads no file, so you read `docs-audit-exclude`, collect each docs file's data-as-of line and
   the date of its last commit (`git log -1 --format=%cs -- <file>`), and build the files -> sources table.
2. Cut the doc areas **by file**, grouped by that table: each area names the files or folders under `docs/project/` its
   doc-writer may change, no path in two areas (compared case-blind), `docs/README.md` in none. A
   folder ends in `/` or `/**`; without it the path counts as one file, and a doc-writer bound to a
   folder named that way can write nothing. The script refuses an overlap, since the check that
   compares parallel workers' write scopes does not see workflow agents. At most 12 areas per run;
   split a larger pass into two runs.
3. Start it: `Workflow` with `scriptPath` set to the absolute path of
   `.claude/skills/act-audit-docs/workflow.js.txt` in the project root, and `args`:

   ```json
   {
     "date": "<today, YYYY-MM-DD>",
     "areas": [
       {"name": "architecture", "docs": ["docs/project/architecture.md"], "code": ["src/"], "focus": "optional",
        "map": [{"doc": "docs/project/architecture.md", "sources": ["src/", "config/app.json", "docs/project/decisions/0001-x.md"]}]},
       {"name": "concepts", "docs": ["docs/project/concepts/"]}
     ],
     "exclude": "none",
     "files": [{"path": "docs/project/architecture.md", "dataAsOf": "2026-09-01", "lastCommit": "2026-10-02"}],
     "wave": "optional: what the last feature wave changed",
     "readme": true
   }
   ```

   `exclude` is the value of `docs-audit-exclude` (`none`, the comma-separated string, or a list): an area path
   matching a pattern is dropped before any prompt is built, an area left without a path gets no checker, and a
   pattern that may match something below a folder of an area goes into that area's prompts as a leave-out line;
   `excluded` in the result lists what was left out. `files` feeds the planning table (`plan` in the result:
   file, area, data as of, last commit, age in days from `date`).

   Per area an `explorer` (read-only, `Cap: 40`) that returns the fixed table `Statement | Verdict | Evidence`;
   the script cuts a table to 40 rows (not readable rows first, then the other deviations, then holds) and appends
   the count of the rest. One further `explorer` (`label: contradictions`) then compares the statements of all areas
   (code and configuration, then ADRs, then docs as source of truth). Then per area a `doc-writer` whose
   `Write scope:` is exactly that area's paths (`Cap: 40`); the areas run in parallel. A last `doc-writer` updates
   `docs/README.md` (`Cap: 15`), unless nothing changed or `readme` is `false`. The hooks hold each of
   them to its cap and write scope, as for any worker.
4. While it runs, start no other worker that writes under `docs/`.
5. The result lists per area `changed`, `corrections`, `code_findings`, `unverified`, its `report` table and its
   `not_readable` rows and `cut_deviations`, the count of deviations that never reached the writer (an area with a
   `not_readable` row or a `cut_deviations` above 0 gets no new data-as-of date), plus
   `changed` for the whole run, the README step's own result as `readme` (`null` when it did not run),
   the `skipped` areas that returned nothing, and for the whole run `plan`, `excluded`, `contradictions`
   (`null` when that pass failed: compare by hand), `not_readable` and `security`. File every `security` entry as an
   inbox report (step 7 of the skill) and name the `not_readable` files in the audit report. Check `git diff -- docs` against it: a code finding becomes a
   task, a skipped area gets an ordinary explorer → doc-writer pair or stays open. Record one outcome
   per agent (`usage.py --outcome explorer|doc-writer standard ...`, `R-role-outcome`), then the
   journal entry and `act-commit` as in the skill.
