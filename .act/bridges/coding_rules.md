<!-- act:default -->
# Coding rules

Rule sets for whoever writes or reviews code in this project — read with
`.act/scripts/rules.py`, or by hand if that script is unavailable: this file only says which sets
and groups are in use, the rule text itself lives under `.act/coding/<set>.md`.

A checked set is imported (`@` before its path, set at session start), so its whole file loads: an
unchecked group in it is **off** — ignore its text. A large set with a `paths:` header is a copy
instead (no `@`): `.claude/rules/act-<set>.md` without its unchecked groups, loaded only when a file
matching those patterns is read; force a mode with `(copy)` or `(import)` after the path, e.g.
`- [x] use: .act/coding/bash.md (copy)`, and change a copy here or in `docs/ai/local/coding/<set>.md`,
never in the copy. An unchecked set stays a bare path and is not
loaded; `act-update` lists a rule set or group the template adds later here (a set unchecked, a group
of a checked set checked).

Check a box below to turn a rule set on, uncheck one to turn it off; the boxes below were
pre-checked from what `init` detected in this project (see `docs/ai/config.md` § `stack` to
correct it), adjust freely — the project always overrides the template (`R-work-override`). A
checked set lists its groups underneath, also checked; uncheck a single group to switch it off,
optionally with a reason after " — ". A whole set takes the same optional reason after its path
(`- [ ] use: .act/coding/go.md — read-only service, no Go`); `init --carry exceptions` carries an
unchecked set into a new project only when it has such a reason.

## Rule sets from the template

<!-- act:coding-rules-sets -->

## Overrides
<!-- act:overrides -->

<!-- replaces `CR-...`: <your version> -->

## Own rules
<!-- act:own-rules -->

<!-- one item per rule, no counterpart in the template -->

<!-- Where a rule goes (this part loads in every session, keep it short):
| Kind | Place |
| :--- | :--- |
| needed in every coding session | here, one imperative line |
| only for some paths | `.claude/rules/<area>.md` with `paths:` (Claude Code only) |
| tied to a framework version | its own rule set with group IDs |
| origin, incident, evidence, IDs | project docs, not loaded |
| derivable from code, stack description | nowhere, or `stack` in `docs/ai/config.md` |
| useful for every project on the template | feedback to the template (`act-feedback`) |
| duplicates a template rule | delete it |
`act-doctor` warns above `own-rules-budget` (`docs/ai/config.md`); files imported with `@` count. -->

## Known deviations
<!-- act:known-deviations -->

<!-- The rule above stays the rule. An existing part of the codebase that deviates from it is named
     here instead of being silently ignored or force-fixed on sight — one line per case: where, and
     why it was checked and deliberately left as is. -->
