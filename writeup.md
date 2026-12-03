# Week 8 — Agent Orchestration: The Recipe Box Sprint

Repo: `starter/` extended with `GET /shopping-list`, `GET /recipes?tag=`, and
`GET /recipes/{id}/scaled`. Final test count: **23 passing** (`pytest`).

> **Honest scope note.** In this submission the agents were *roles inside one Claude session*
> that I (the student) directed, switching between worktrees. The worktree isolation, the
> branches, the merge conflict and every probe output below are real and reproducible from the
> git history, but the two Part I tasks were executed one after another, not on two
> simultaneously running agent processes. See "What I would do differently".

## 1. Concurrency notes (Part I)

**Tasks:** #1 Shopping list (`task-a-shopping-list`) and #2 Tag filter (`task-b-tag-filter`),
chosen because they touch different endpoints and have no data dependency.

**Worktree setup**
```bash
git worktree add ../recipe-task-a -b task-a-shopping-list
git worktree add ../recipe-task-b -b task-b-tag-filter
```
Each worktree has its own checkout *and its own `recipes.db`* (the DB path is relative to
`main.py`), so one agent's test data could never leak into the other's tests. Each agent ran
`pytest` only inside its own worktree (A: 6 pass, B: 5 pass) and committed on its own branch.

**Collisions and risks observed**
- **Real conflict:** both branches appended new tests to the end of `test_main.py`. The second
  `git merge` stopped with `CONFLICT (content): Merge conflict in test_main.py`. Resolution: keep
  both blocks (they were independent). Lesson: appending to the same file tail is a guaranteed
  conflict; per-feature test files (`test_shopping.py`, `test_tags.py`) would avoid it.
- **Clean-by-luck:** both agents changed the import line to `from fastapi import ..., Query`
  identically, so git merged `main.py` without conflict. That was luck, not design.
- **Semantic risk (not caught by git):** `main.py` is a single file, so any two agents editing
  nearby routes risk silent logic overlap. Tag filter changes `list_recipes`; shopping list adds
  a new route, so they were safe, but a later pair (e.g. Favorites + Tag filter) would both
  touch `_row_to_recipe` / the `recipes` schema.
- **Verification after merge:** full suite re-run on `main` after resolving: 8 passed.

## 2. Generator–critic transcript (Part II)

**Task:** #3 Ingredient scaling, on branch `task-c-scaling`, one commit per round.
**Rubric given to the critic:** (1) correctness, (2) tests, (3) clarity. The critic had to run
the code, not just read it.

**Round 1 — Generator v1** (`fb3efc9`): split each ingredient on the first space and multiply
the first token as a float.

**Critic review 1: REVISE.** Probe (`salt`, `2 eggs`, `1/2 cup milk` etc., factors 2/0/-1/0.5):
every call raised `ValueError: not enough values to unpack`.
- Correctness: unquantified ingredient (`"salt"`) crashes the endpoint (HTTP 500).
- Correctness: `factor=0` and negative factors are accepted.
- Clarity: output leaks float formatting (`"400.0 g flour"`).
- Tests: happy path only; no unquantified item, bad factor or 404 test.

**Round 2 — Generator v2** (`f67e5a1`): regex for the leading number; unquantified lines are
returned unchanged; `factor: float = Query(..., gt=0)` (422 on bad factor); integer-looking
results printed without `.0`; added 4 tests (12 pass).

**Critic review 2: REVISE.** Tests were green, so the critic probed realistic recipe text:

| input (×2) | v2 output | verdict |
|---|---|---|
| `1/2 cup milk` | `2/2 cup milk` | wrong (should be `1 cup`) |
| `1 1/2 cups flour` | `2 1/2 cups flour` | wrong (should be `3 cups`) |
| `2-3 cloves garlic` | `4-3 cloves garlic` | wrong (`4-6`) |
| `½ tsp salt` | `½ tsp salt` | silently unscaled |
| `1,5 kg potatoes` | `2,5 kg potatoes` | wrong |

- Correctness (blocker): silently corrupted quantities are worse than the v1 crash.
- Rule set for v3: never emit a corrupted quantity; if the quantity can't be parsed safely,
  return the line unchanged.
- Tests: none cover fractions, ranges or unicode fractions.

**Round 3 — Generator v3** (`8b63f93`): `fractions.Fraction`-based parser supporting integers,
decimals, `1/2`, mixed numbers `1 1/2`, unicode fractions `½`/`1½`, and ranges (`2-3`, `2 to 3`);
a lookahead rejects ambiguous prefixes like `1,5`, so those lines are returned untouched. Added
an 11-case parametrized test (23 pass).

**Critic review 3: APPROVED.** Re-probed: `2 tomatoes ×3 → 6 tomatoes` (not mistaken for a
"2 to 3" range), `1 to 2 tbsp oil ×2 → 2 to 4 tbsp oil`, `1½ cups sugar ×2 → 3 cups sugar`,
empty string and leading whitespace safe. Non-blocking nits left as known limitations:
`3/4 cup × 0.1` rounds to `0.07` (2-decimal rounding), and quantities that don't start the line
(`Juice of 2 lemons`) are intentionally not scaled.

Result: **2 full revision rounds** (v1→v2→v3) before sign-off.

## 3. Autonomy levels and supervision

| Agent | Autonomy allowed | Supervision |
|---|---|---|
| Task A / Task B implementers | Edit files and run `pytest` only inside their own worktree; commit to their own branch; **no** merging, no pushes, no touching the other worktree | I reviewed each diff and test run, and performed both merges myself |
| Generator (Part II) | Write/revise code and tests on `task-c-scaling`; may run `pytest` | Revised only against the critic's written findings; one commit per round |
| Critic (Part II) | **Read-only**: may run code and probes, may not edit source | Required to produce evidence (probe output) for each finding and a verdict |

Merges to `main` and conflict resolution were human-gated; agents never merged on their own.

## 4. What I learned

Orchestration is mostly about boundaries: separate worktrees (and separate databases) made
parallel work safe, but the one conflict we hit, both agents appending to `test_main.py`, shows
that shared files are the real collision surface, so tasks should be split by file, not just by
feature. The critic only added value once it was forced to *run* the code with realistic inputs:
reading v2 would have passed it, while probing exposed silent data corruption that green tests
had hidden. Giving the critic a read-only role and a concrete rubric kept the loop honest and
made each round's change traceable in git. A concurrent setup is only a win if a human still
owns merging and verification afterwards.

## What I would do differently

Run Tasks A and B on two truly simultaneous agent sessions (e.g. Antigravity Agent Manager or
two CLI tabs), and run the critic as a separate fresh-context agent so it can't share the
generator's blind spots.
