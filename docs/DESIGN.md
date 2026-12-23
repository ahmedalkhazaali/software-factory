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
    G2 -->|pass| GI{integrity}
    GI -->|pass| G3{lint}
    G3 -->|pass| G4{tests}
    G4 -->|pass| G5{coverage}
    G5 -->|pass| R[Reviewer]
    R -->|approved| M{mutation score}
    M -->|strong enough| Ship[build/ + factory-report.json]
    M -->|control run fails| F
    M -->|weak: surviving bugs| H[Planner adds tests]
    H -->|pass on build| M
    H -->|fail on build: real bug| F
    Ship -.->|--pr| PR[pull request]
    G1 -->|fail| F[feedback]
    G2 -->|fail| F
    GI -->|fail| F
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
- **Gates** (scope, syntax, integrity, lint, tests, coverage, mutation). Plain deterministic Python. They are cheap,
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
Gates run in cost order (scope → syntax → integrity → lint → tests → coverage → review → mutation)
and stop at the first failure, so a broken build never spends a test run or a review call. The
Builder's next attempt gets the failing gate's output together with the code that failed: each
call is a separate conversation, so it would otherwise be fixing code it can't see.

### 4. Structured hand-offs
`ClaudeLLM` uses structured outputs, with the JSON schema of a Pydantic model. A
reply that does not validate, or that is cut off or declined, raises `LLMError`
and the run is reported as `error`. Its tokens are counted first, because a failed
call is still billed. Server-side refusal fallback is enabled, and each attempt is
priced at the model that ran it.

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
branch are never touched, and the PR description is the run's gate table. Only the files
the report lists as shipped are committed, not whatever else is in the output directory.
A missing `gh` or git remote is reported before the run starts, not after it is paid for. Humans
then accept the work the same way they accept any change.

### 8. Measured against tests it never sees
The factory grades itself with the Planner's own tests, so a weak plan can ship
wrong code with every gate green. `factory eval` re-grades each shipped build on
hidden tests and reports ship rate, hidden-test pass rate, attempts and cost. The builds
that shipped but fail the hidden tests are counted separately, because they are the
failure the gates exist to prevent. The
eval is checked too: CI runs every case's reference solution against its hidden
tests, so a failing case always means the factory fell short, never that the
case can't be solved.

`--trials N` runs each case N times. Trials share nothing: each has its own model client,
workspace and output directory, since leftovers from one trial can help or break the next
([Anthropic's guide to agent evals](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents)
gives examples). For c correct runs out of N, pass@k is `1 - C(N-c, k) / C(N, k)` and pass^k is
`C(c, k) / C(N, k)`: the share of k-run subsets with at least one correct run, and with only
correct runs. Plugging the observed rate into `1 - (1-p)^k` and `p^k` instead would be biased for
small N. Every case is run once before any is run twice, so a suite stopped by its budget still has
balanced data. The run the budget cut short is left out rather than counted as a failure.

### 9. Test strength is measured, not assumed
Coverage says a line ran; it doesn't say the tests would notice if it were wrong.
After the last gate passes, `mutation.py` plants one bug at a time in the build
(swapped operators and comparisons, constants off by one) and reruns the acceptance
tests. The score and the surviving bugs go into the report. The same tool keeps the
eval suite honest: CI requires each case's hidden tests to catch every planted bug
in its reference solution.

When the score falls short of `--min-mutation-score` (50% by default), the fix goes to whoever
owns the problem. Weak tests are the Planner's, and the Builder can't touch them, so
retrying the Builder would only burn attempts. Instead, the Planner gets the surviving
bugs and writes new test files to catch them, deriving expected values from the spec,
not from the code. The rules keep this honest:

- **Add only.** The Planner can't edit or delete an existing test, because doing so
  could raise the score by weakening a test. A new `conftest.py` is refused too, since it
  could skip other tests.
- **New tests can find real bugs.** If they fail on the current build, the build was
  wrong in a way the first tests missed. That failure goes to the Builder as feedback
  for its next attempt, and the new tests stay in the plan.
- **Bounded.** After `--harden-rounds` rounds without reaching the score, the run is
  rejected. Equivalent mutants, which change no behavior, can't be killed; the
  Planner notes them, and a threshold below 100% leaves room for them.

### 10. Execution behind one interface
Every gate that runs code goes through a `Runner` (`sandbox.py`). `LocalRunner` is a
subprocess; `DockerRunner` is a locked-down container. Gates, the pipeline and the
eval suite don't know which one they have, so a stronger sandbox (gVisor,
Firecracker, a remote executor) slots in without touching them.

### 11. Everything is reported
Every run, even a failed or crashed one, writes `factory-report.json`: the plan,
each attempt's gates and details, the files that shipped, LLM calls, tokens, estimated
cost and wall time. That file is what a human reviews, and what a dashboard or CI job
would consume.

### 12. The build is a suspect, not a witness
The tests import the build, so its code runs inside the pytest process and can lie about the
result. An exit code of 0 is easy to fake. The defence has four layers, each covering for the one
before:

1. **Integrity gate** (`integrity.py`). Reads the source and rejects what ordinary code has no use for:
   importing the test tools, `os._exit`, `eval`, `sys.modules`, stack frames, an `__eq__` that ignores
   its argument. It gives the Builder a clear reason. `sys.exit`, `argparse`, `inspect.signature` and
   the like stay allowed. Disguised names (`getattr(os, "_ex" + "it")`) get past it.
2. **Positive evidence.** The tests gate reads the names of the test functions from the Planner's
   source, and requires pytest's own report to show each of them finished, with none skipped.
   An early exit, a skip or a truncated run therefore fails, whatever the exit code. The hidden tests
   in `factory eval` are graded the same way.
3. **Mutation score.** If the tests have been switched off, they also stop noticing planted bugs, so the
   score collapses. A control run with no bug planted comes first: code that fails when only its
   formatting changes is watching its own source.
4. **What ships is what was judged.** Each attempt gets a new workspace, and the shipped files come from
   the stations' hand-offs, not from the workspace where the code has run.

**What still gets through.** A build that hardcodes the tested answers passes every gate; only the
Reviewer, or the hidden tests in an eval, can catch it. So can code written against these exact
checks, for example code that disguises its names, patches pytest, and fails on purpose when it
detects a mutant.

**Why not run the build in another process?** Then it could not touch pytest at all. But the tests
call it as a normal Python module, passing and receiving any object, raising exceptions and sharing
state. A proxy would have to imitate all of that across the boundary, which is a lot of machinery, and
it would still not stop hardcoded answers. It becomes worthwhile when specs have a narrow interface,
such as a command line or an HTTP API.

### 13. A spending limit outside the pipeline
`Budget` wraps the `LLM`, so the pipeline and the stations don't know it exists. It checks before each
call and raises once the limit is reached, which ends the run as `over budget`. One `Budget` can cover
many runs, which is how an eval suite shares a single limit. If a model without a listed price
answers, spending can no longer be tracked, so the next call is refused.

## Security model

| Risk | Mitigation |
|---|---|
| Path traversal in model-chosen file names | `safe_path` rejects absolute paths, drive letters, `..`, and names Windows would rewrite, before any write |
| Model-written code reading credentials from the environment | Docker: no host environment at all. Local: only an allowlist of variables Python needs (`HOST_VARIABLES`) |
| Model-written code reading credentials from disk | Docker: only the workspace is mounted. Local: **not prevented**, and there is network access to send them; this is the main reason to use Docker |
| Exfiltration or downloads | Docker: `--network none` |
| Tampering outside the workspace | Docker: read-only root filesystem, only the workspace mounted, all capabilities dropped, `no-new-privileges` |
| Fork bombs, memory or CPU exhaustion | Docker: `--pids-limit 128`, 512 MB memory, 1 CPU |
| Code that fakes its own test results | Integrity gate, positive evidence, mutation score (decision 12); not airtight |
| Runaway generated code | Timeout per gate (default 60 s); locally the process tree is killed; the container is killed by name, since killing the client alone leaves it running |
| Arbitrary code execution | Contained by Docker; `--sandbox local` is **not** isolated and is meant for trusted demo code |

The sandbox image (`sandbox.Dockerfile`) holds only the gate tools (pytest,
coverage, ruff): no factory code, SDK or credentials. CI builds it and runs escape
tests that try to reach the network, read credentials and write outside the
workspace; CI fails if those tests are skipped.

Containers share the host kernel. For hostile code at scale, use a VM-backed
runtime such as gVisor or Firecracker behind the same `Runner` interface.

## Limits and next steps

- **Leftover processes on Windows**: with `--sandbox local`, a process that generated code starts and
  abandons is killed on a timeout, but not if the run finishes normally first.
- **More gates**: type checking (mypy), dependency and secret scanning.
- **Parallel lines**: split large specs into independent modules and build them
  concurrently.
- **Bigger eval suite**: more and harder cases, and results tracked over time.
