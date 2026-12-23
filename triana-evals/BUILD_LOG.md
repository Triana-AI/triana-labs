# Triana Evals: build log

One entry per build step: what was built, what the verifier checked, how it stands against
`SPEC.md`, and anything redone. The verifier is separate from both the test author and the
implementation author.

## Step 1: formats, task store, set version, changelog (24 Dec 2026)

**Built.** `tasks add`, `tasks edit`, `tasks retire`, `tasks list`. Data models for every file
format in SPEC section 4. Set version and append-only changelog.

**Roles.** Tests: Sonnet. Implementation: Opus. Verifier: the orchestrating session.

**Verified.**

| Check | Result |
|---|---|
| Frozen acceptance tests | 68 of 68 pass on Python 3.14 and on Python 3.11 |
| Tests were RED before the implementation | 68 of 68 failed, all from the missing command line |
| Tests untouched by the implementation author | `git diff` on `tests/` and `SPEC.md` is empty |
| Lint, format, strict types | `ruff check`, `ruff format --check`, `mypy --strict` all clean |
| Verifier's own run of the command line | 17 extra cases, listed below |

Verifier's extra cases, none of them in the frozen tests: non-ASCII text is stored as real UTF-8; the
set version equals a value computed separately from the stored files; a path-traversal id, an
upper-case id, an unknown field, a judge check without a question, a number given where a boolean is
needed, and a scenario task carrying a conversation are each refused with exit code 2, one error
line and no traceback; retiring twice is refused; re-adding the id of a retired task is refused and
leaves the set directory byte-identical; a missing set directory lists as an empty set.

**Against the spec.**

| SPEC item | State |
|---|---|
| Section 4 formats: Message, Task, Check (9 kinds), Changelog line | Done and tested |
| Section 4 formats: Trace, Trial row, Error row, Run manifest, Label | Defined; not yet used or tested (steps 2 to 5) |
| Set version | Done and tested |
| `tasks add / edit / retire / list` | Done and tested |
| Exit codes and `--json` | Done and tested |

**Interpretations made, now part of the contract.** Unset optional arguments of a check (for example
`case_sensitive`) and a message's unset `time` are left out of the stored file; every top-level task
field is always written. The set version hashes ASCII-escaped JSON.

**Known gap.** If the changelog append fails after the task file is written, the two can disagree.
Not tested.

**Redone.** Nothing.
