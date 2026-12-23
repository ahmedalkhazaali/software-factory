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
    G5 -->|pass| G6{canary}
    G6 -->|pass| R[Reviewer]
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
    G6 -->|fail| F
    R -->|rejected| F
    F -->|next attempt, up to N| B
```

**Model stations** (Planner, Builder, Reviewer) each make one structured Claude call and return a
Pydantic model, so nothing is parsed out of free text. **Gates** are plain Python: cheap, repeatable,
and impossible to talk out of a verdict.

## Key decisions

### 1. Code orchestrates; the model does the creative work
Order, retries and stopping are ordinary Python in `pipeline.py`, not left to an agent loop, so a run is
predictable, testable and easy to audit. Stations depend on an `LLM` protocol, not the SDK: `ScriptedLLM`
replays canned hand-offs, so CI and `--demo` run the whole line with no key and no network.

### 2. The Builder cannot touch the tests
The Planner writes the acceptance tests before any code exists. The `scope` gate rejects Builder output
outside the planned modules, which blocks the classic failure of an agent that "fixes" a red build by
editing the test.

### 3. Cheapest gates first
A broken build never spends a test run or a review call. The Builder's next attempt gets the failing
gate's output together with the code that failed, because each call is a separate conversation. The lint
gate runs only bug-finding rules, so it never sends the Builder round the loop over taste.

### 4. The build is a suspect, not a witness
The tests import the build, so its code runs inside the pytest process and can lie about the result.
Four layers, each covering for the one before:

1. **Integrity.** Reads the source and rejects what ordinary code has no use for: importing the test
   tools, `os._exit`, `eval`, stack frames, an `__eq__` that ignores its argument. Its value is a clear
   message to the Builder; disguised names (`getattr(os, "_ex" + "it")`) get past it.
2. **Evidence.** The names of the test functions are read from the Planner's source, and pytest's own
   report must show each of them finished, passing and not skipped, whatever the exit code.
3. **Canary.** The tests are changed to expect wrong answers, and must then fail. This doesn't look for
   any particular trick, only for its effect.
4. **What ships is what was judged.** Every gate gets a new workspace with a random name, and the shipped
   files come from the stations' hand-offs, not from a workspace where the code has run.

**How the canary changes a test.** Each run changes one assertion in every test function: `<` becomes
`>=`, `raises(ValueError)` becomes another exception, and an expected value becomes a wrong one. A value in a
`parametrize` table is changed in the table. Then it does the same with the tests' own answers swapped
around, which look right to code that reads them. It takes at most ten test runs.

**The wrong values are random**, because always adding 1 let an object equal to every second number
through. Three kinds of change take turns: a close number, one as round as the original, and one with the
same remainder for every divisor up to 10 (for text: longer, the same length, or another case). The seed
is new for every attempt and is recorded with the verdict, never in the workspace. The same seed, tests and
code, all in the report, repeat the verdict: `canary(..., seed=N)`.

**It must never reject an honest build**, so it changes only assertions that are certain to run (not those
under an `if`, or in a loop that may be empty), and only to something certainly false: a value never
equal to the original, and nothing inside a `pytest.approx` tolerance. The rest are
counted, not passed in silence: the run prints `4/5 assertions fail when made wrong`. CI checks that
every reference solution passes. One honest build would be refused: a spec that really asks for an object
equal to everything.

**What still ships** (`SHIPPED` in `tests/test_cheats.py`): hardcoding the tested answers, which only the
Reviewer or hidden tests can catch, and code written against the canary itself. That can compare the
test file with the original, count its runs somewhere outside the workspace, or read an answer and use it
only if it looks plausible. Random values stop the version of that last one in the suite in 6 of 24 seeds,
and make no real difference to the other three.

**Why not run the build in another process?** The tests pass it any object, catch its exceptions and share
its state, and a proxy would have to imitate all of that. It would still not stop hardcoded answers. It
becomes worthwhile when specs have a narrow interface, such as a command line or an HTTP API.

### 5. Test strength is measured, not assumed
Coverage says a line ran, not that the tests would notice if it were wrong. `mutation.py` plants one bug at
a time and reruns the tests. A control run with no bug planted comes first: code that fails when only its
formatting changes is watching its own source. The score measures tests and is not a defence against
cheats, so it has no default minimum.

With `--min-mutation-score`, weak tests go back to the Planner, since the Builder can't touch them. It may
**only add** test files, because an edit could raise the score by weakening a test. If the new tests fail
on the current build, they found a real bug, and it goes to the Builder. The rounds are bounded, and a
minimum below 100% leaves room for mutants that change no behavior.

### 6. The eval asks whether any of this is worth it
The closest published comparison found that it might not be:
[Zettl and Gosmar (2026, preprint)](https://arxiv.org/abs/2610.37700) ran a planner, coder and reviewer
pipeline against a single call to the same model on 135 tasks. It cost 3.22 times as much and solved
no more tasks. This factory adds what that one lacked, executable gates, retries and the option to refuse,
so the claim to test is about precision: **when it ships, is it right more often, and at what cost?**
`--baseline` answers each case with one call as well: same model, effort and spec, same hidden tests, and
no way to refuse.

- **The task is the unit.** Five runs of one task say how much the model varies, not how the arms do on
  other tasks. Intervals count each task once. The arms are compared by task with an exact sign-flip test, and
  with a bootstrap over tasks, which is rough for so few.
- **The suite is small.** With 8 cases, p < 0.05 takes at least 6 that differ, nearly all in the same
  direction. A smaller real difference will read as "could be chance".
- **The arms take turns**, and only trials that both finished are compared, so a budget stop favours neither.
- **Wrong tests are told apart from wrong builds.** The Planner's tests also run on the reference
  solution. If they fail it, they demand something wrong, or something the spec leaves open, and would
  refuse correct work. Refused builds are graded on the hidden tests too. Neither costs a model call.
- **Infrastructure failures are not counted**, or an outage would look like a worse model. A run cut
  off by the budget isn't either, and the summary says that this can make the rates too high.

*Not covered:* a stronger baseline with the same budget, such as the best of several single calls. How
hard the cases are for current models is also unknown until someone runs them live.

`--trials N` runs share nothing, since leftovers from one can help or break the next
([Anthropic's guide to agent evals](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents)
gives examples). For c correct runs out of N, pass@k is `1 - C(N-c, k) / C(N, k)` and pass^k is
`C(c, k) / C(N, k)`, because plugging the observed rate into `1 - (1-p)^k` and `p^k` is biased for small N.

The suite is checked as well: CI requires every reference solution to pass its hidden tests, and the
hidden tests to catch every planted bug in it.

### 7. Failed calls still cost money
A reply that is cut off, declined or invalid ends the run as `error`, but its tokens are counted first,
at the price of the model that answered. `Budget` wraps the `LLM`, so the pipeline doesn't know it exists, and
one budget can cover a whole suite. If a model without a listed price answers, the next call is refused.

### 8. Delivery through the normal review path
With `--pr`, a shipped build becomes a pull request. The commit is made in a temporary `git worktree`, so
the user's checkout is never touched, and holds only the files the report lists. A missing `gh` or
remote is reported before the run starts, not after it is paid for.

### 9. Everything is reported
Every run, even a crashed one, writes `factory-report.json`: the plan and its tests, each attempt's code and
gates, tokens, cost and time.

## Security model

| Risk | Mitigation |
|---|---|
| Path traversal in model-chosen file names | `safe_path` rejects absolute paths, drive letters, `..`, and names Windows would rewrite, before any write |
| Model-written code reading credentials from the environment | Docker: no host environment at all. Local: only an allowlist of variables Python needs (`HOST_VARIABLES`) |
| Model-written code reading credentials from disk | Docker: only the workspace is mounted. Local: **not prevented**, and there is network access to send them; this is the main reason to use Docker |
| Exfiltration or downloads | Docker: `--network none` |
| Tampering outside the workspace | Docker: read-only root filesystem, only the workspace mounted, all capabilities dropped, `no-new-privileges` |
| Fork bombs, memory or CPU exhaustion | Docker: `--pids-limit 128`, 512 MB memory, 1 CPU |
| Code that fakes its own test results | Integrity, evidence and canary (decision 4); not airtight |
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
- **Bigger eval suite**: enough cases to detect a moderate difference, and results tracked over time.
