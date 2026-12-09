# Design

## Goal

Turn a short, human-written spec into code that is **tested, reviewed and
traceable**, with as little human coordination as possible. Keep the human in
charge of two things only: **intent** (the spec) and **acceptance** (the report).

## Architecture

```mermaid
flowchart LR
    S[spec.toml] --> P[Planner]
    P -->|modules + acceptance tests| B[Builder]
    B --> G1{scope}
    G1 -->|pass| G2{syntax}
    G2 -->|pass| G3{lint}
    G3 -->|pass| G4{tests}
    G4 -->|pass| G5{coverage}
    G5 -->|pass| R[Reviewer]
    R -->|approved| Ship[build/ + factory-report.json]
    Ship -.->|--pr| PR[pull request]
    G1 -->|fail| F[feedback]
    G2 -->|fail| F
    G3 -->|fail| F
    G4 -->|fail| F
    G5 -->|fail| F
    R -->|rejected| F
    F -->|next attempt, up to N| B
```

There are two kinds of station:

- **Model stations** (Planner, Builder, Reviewer). Each makes one structured
  Claude call and returns a Pydantic model (`Plan`, `Build`, `Review`). Nothing
  is parsed out of free text.
- **Gates** (scope, syntax, lint, tests, coverage). Plain deterministic Python. They are cheap,
  repeatable and cannot be talked out of a verdict.

## Key decisions

### 1. Code orchestrates; the model does the creative work
The control flow (order, retries, when to stop) is ordinary Python in
`pipeline.py`, not left to an agent loop. The line is fixed and every step is
checked, so the run is predictable, cheap to test, and easy to audit. The models
do what code cannot: plan, write code and judge it.

### 2. Separation of duties: the Builder cannot touch the tests
The Planner writes the acceptance tests before any code exists (test-first). The
`scope` gate rejects any Builder output outside the planned modules, which blocks
the classic failure of an agent that "fixes" a red build by editing the test.

### 3. Cheapest gates first
Gates run in cost order (scope → syntax → lint → tests → coverage → review) and stop at the first
failure, so a broken build never spends a test run or a review call. The failing
gate's output becomes the Builder's feedback on the next attempt.

### 4. Structured hand-offs
`ClaudeLLM` uses structured outputs (`messages.parse` with a Pydantic schema). A
reply that does not validate, or that is cut off or declined, raises `LLMError`
and the run is reported as `error`. Server-side refusal fallback is enabled.

### 5. A swappable model behind a protocol
Stations depend on the `LLM` protocol, not the SDK. `ScriptedLLM` replays canned
hand-offs, so the whole pipeline is tested in CI with no key and no network, and
`--demo` shows a full run offline.

### 6. Gates catch what tests miss
Passing tests prove little if they barely run the code, so the tests run under
coverage.py and the coverage gate fails below a threshold (80% by default). The
lint gate runs only bug-finding ruff rules (pyflakes, bugbear), not style rules,
so it never sends the Builder round the loop over taste.

### 7. Delivery through the normal review path
With `--pr`, a shipped build becomes a pull request, not files dropped in place.
The commit is made in a temporary `git worktree`, so the user's checkout and
branch are never touched, and the PR description is the run's gate table. Humans
then accept the work the same way they accept any change.

### 8. Measured against tests it never sees
The factory grades itself with the Planner's own tests, so a weak plan can ship
wrong code with every gate green. `factory eval` re-grades each shipped build on
hidden tests and reports ship rate, hidden-test pass rate, attempts and cost. The
eval is checked too: CI runs every case's reference solution against its hidden
tests, so a failing case always means the factory fell short, never that the
case can't be solved.

### 9. Everything is reported
Every run, even a failed or crashed one, writes `factory-report.json`: the plan,
each attempt's gates and details, LLM calls, tokens and wall time. That file is
what a human reviews, and what a dashboard or CI job would consume.

## Security model

| Risk | Mitigation |
|---|---|
| Path traversal in model-chosen file names | `safe_path` rejects absolute paths, drive letters and `..` before any write |
| Model-written code reading the factory's credentials | The tests gate strips `ANTHROPIC*` variables from the subprocess environment |
| Runaway generated code | Test run timeout (default 60 s) |
| Arbitrary code execution | **Not solved in-process.** Run live builds in a container or VM |

## Limits and next steps

- **Sandboxing**: run the tests gate in an ephemeral container instead of a subprocess.
- **More gates**: type checking (mypy), mutation testing, dependency and secret scanning.
- **Parallel lines**: split large specs into independent modules and build them
  concurrently.
- **Bigger eval suite**: more and harder cases, several runs per case to measure
  variance, and results tracked over time.
