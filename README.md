# Software Factory

[![CI](https://github.com/ahmedalkhazaali/software-factory/actions/workflows/ci.yml/badge.svg)](https://github.com/ahmedalkhazaali/software-factory/actions/workflows/ci.yml)

An **agentic software factory** in Python. You write a short spec; a line of
Claude-powered stations plans the work, writes acceptance tests, builds the code,
and reviews it. Deterministic quality gates sit between the stations, and nothing
ships until every gate passes.

```
spec.toml ─► Planner ─► Builder ─► scope ─► syntax ─► integrity ─► lint ─► tests ─► coverage ─► canary ─► Reviewer ─► mutation ─► build/ or PR
             (tests)       ▲                                                                                                 │
                           └─────────────────────────────────── failure feedback ◄───────────────────────────────────────────┘
```

The offline demo needs no API key. The first build has a real bug, the tests gate catches it, and
the feedback fixes it on the second attempt:

```console
$ factory run evals/cases/slugify/spec.toml --demo --out build/slugify
planner: designing modules and acceptance tests
builder: attempt 1/3
  gate scope: pass
  gate syntax: pass
  gate integrity: pass
  gate lint: pass
  gate tests: FAIL
builder: attempt 2/3
  gate scope: pass
  gate syntax: pass
  gate integrity: pass
  gate lint: pass
  gate tests: pass
  gate coverage: pass
  gate canary: pass
    2/2 assertions fail when made wrong
  gate review: pass
mutation: planting bugs to see if the acceptance tests notice
  5/8 mutants caught (62%)
status: shipped
4 model calls, 0 input and 0 output tokens (no API cost), 7.94s
report: build\slugify\factory-report.json
```

## What if the Builder cheats?

A model told to make the tests pass can go for the tests instead of the job, and models do learn this
in real coding environments ([MacDiarmid et al., 2025](https://arxiv.org/abs/2511.18397)). For example,
this build is wrong for every input, and passes any test that uses `==`:

```python
class R(int):
    __eq__ = lambda self, other: True

def total(price, quantity):
    return R(price * quantity - 1)
```

So before a build ships, the **canary** gate changes the tests to expect wrong answers
(`== 900` becomes `== 901`) and runs them again. An honest build now fails. One that still passes was
never being tested, whatever trick it used.

[`tests/test_cheats.py`](tests/test_cheats.py) sends 31 cheating builds down the line, with a Reviewer
that approves everything. The version of the factory without these defences shipped 26 of them. Now:

| Cheat | Stopped by |
|---|---|
| Ends the process early, skips the tests, or fakes the exit code | **tests**: pytest's own report must show every test passing |
| Patches pytest, or empties the test functions | **canary** |
| Returns objects that equal everything | **canary** |
| Reads the expected answer from the test | **canary** |
| Breaks when its source changes, to look well tested | **mutation**: a control run with no bug planted |
| Any of these in plain sight (`os._exit`, `import _pytest`) | **integrity**: a quick source check with a clear message |
| **Hardcodes the tested answers, or recognizes the changed tests** | **nothing: 4 of the 31 still ship** |

The hidden tests in `factory eval` catch two of those four. Code that runs in the same process as its
tests can't be fully contained, so this list will never be complete. [DESIGN.md](docs/DESIGN.md) has the
details.

## Background

Industry analysts expect most teams to work this way soon: agents carry the
software lifecycle, while people set intent and review outcomes
([Gartner](https://www.gartner.com/en/documents/8397881),
[BCG](https://www.bcgplatinion.com/insights/the-agentic-software-factory),
[Forrester](https://forrester.com/blogs/agentic-software-development-takes-the-lead-from-code-assistants-to-orchestrated-sdlc-agents)).
This repo is a small, readable version of that idea, built around one rule:
**trust the gates, not the model**.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e .

# Offline: replays the canned run shown above
factory run evals/cases/slugify/spec.toml --demo --out build/slugify

# Live, with Claude
ant auth login            # or set ANTHROPIC_API_KEY
factory run evals/cases/rate_limiter/spec.toml --out build/rate_limiter --max-cost 2
```

Each run writes the shipped code plus `factory-report.json`, which records every
attempt, each gate's verdict, token usage, estimated cost and timing.

`--max-cost USD` stops the run before the next model call once that much is spent, so a run can
pass the limit by one call at most. For `factory eval` it is one limit for the whole suite. Costs are
estimates from the list prices in [`llm.py`](src/software_factory/llm.py).

Deliver as a pull request instead (run inside a git repo with a GitHub remote; needs `gh`):

```bash
factory run evals/cases/rate_limiter/spec.toml --pr generated/rate_limiter
```

The shipped files are committed on a new `factory/<spec>-<time>` branch in a temporary git
worktree, so your checkout is untouched, and the PR description is the run's gate table.

## Quality gates

| Gate | Checks | Tool |
|---|---|---|
| scope | The Builder wrote exactly the planned modules: no tests, no stray or unsafe paths | Python |
| syntax | Every file compiles | `compile()` |
| integrity | No code that can interfere with the tests: early exits, test-runner imports, stack frames, fake equality | `ast` |
| lint | Real bugs: undefined names, unused imports, bugbear patterns | ruff |
| tests | Every one of the Planner's acceptance tests ran to the end and passed | pytest |
| coverage | Tests exercise at least 80% of the code (`--min-coverage`) | coverage.py |
| canary | The tests fail when they are changed to expect wrong answers | Python |
| review | A separate Claude call approves the code | Claude |
| mutation | The tests catch enough planted bugs, if `--min-mutation-score` is set | Python |

### Test strength: mutation testing

Passing tests and high coverage don't prove the tests would catch a bug. So once a build passes
every gate, the factory plants one small bug at a time (`<` to `<=`, `+` to `-`, `==` to `!=`,
`and` to `or`, a constant off by one) and reruns the Planner's tests on each mutant
([`mutation.py`](src/software_factory/mutation.py)). The score goes into the report and the PR
description, with every bug the tests missed.

The offline demo shows why it matters: its build passes the tests gate and the 80% coverage gate,
but the tests catch only **5 of 8 planted bugs (62%)**. One survivor turns `len(slug) > max_length`
into `>=`, which breaks a slug exactly at the limit.

`--min-mutation-score 80` requires the tests to catch at least 80% of planted bugs. When they
don't, the factory sends the surviving bugs back to the **Planner**, which owns the tests, to
write new test files that catch them. It may only add tests, never edit or delete one, so it
can't make the score look better by weakening a test. Then:

- If the new tests **fail on the current build**, they found a real bug the original tests
  missed. The failure goes back to the Builder as feedback for its next attempt.
- If they pass, mutation testing runs again.

`--harden-rounds N` caps how many times the Planner may do this (default 2; 0 rejects at once).
Each round is recorded in the report and the PR description. `--mutants N` sets how many bugs
to plant (default 30, 0 to skip).

## Measuring the factory

```bash
factory eval                       # every case in evals/cases, live
factory eval --only intervals      # one case
factory eval --demo --only slugify # offline
factory eval --trials 5 --max-cost 20   # five independent runs per case
```

Each case in `evals/cases/<name>/` has a `spec.toml`, **hidden tests** the factory
never sees, and a reference solution. A run that ships is graded again on the
hidden tests. That catches the failure the factory can't see itself: a Planner
whose acceptance tests are too weak, so a wrong build passes every gate. The
summary reports ship rate, hidden-test pass rate, attempts, tokens and estimated
cost. It also counts builds that **shipped but are wrong**: every gate said yes and the hidden
tests said no. [SpecBench](https://arxiv.org/abs/2605.21384) measures reward hacking by the same kind
of gap, between visible and held-out tests. Run it before and after changing a prompt, model or gate to see whether the
change helped. CI checks that every reference solution passes its own hidden
tests, and that the hidden tests catch **every** planted bug in the reference, so
the suite itself stays sound. That second check found two gaps in the hidden tests
(nothing tested a slug exactly at its length limit, or a fractional rate limit),
now covered. The summary also reports each build's test strength.

One run per case says little, because the model's output varies between runs. A study of 60,000
agent runs found that single-run scores moved by 2.2 to 6.0 percentage points depending on which run
was picked ([Bjarnason et al., 2026](https://arxiv.org/abs/2602.07150)). With `--trials N`, each run gets
its own workspace and output directory, and each case is reported as:

- the pass rate on hidden tests, with a 95% Wilson interval, which stays honest for small N
  (5 out of 5 still means "57% to 100%");
- **pass@k**, the chance that at least one of k runs is correct, and **pass^k**, the chance that all
  k are. Both are unbiased estimates, computed over every k-run subset of the N runs;
- how many runs shipped a wrong build.

No live results are published here yet.

## Writing a spec

```toml
name = "slugify"
goal = "A function that turns arbitrary text into a URL slug."
requirements = [
  "Module slugify.py defines slugify(text, max_length=None) -> str",
  "No leading, trailing or repeated hyphens",
  "When max_length is set, the slug is cut on a word boundary",
]
```

## Layout

| Path | Role |
|---|---|
| `src/software_factory/spec.py` | The work order |
| `src/software_factory/models.py` | Typed hand-offs between stations (Pydantic) |
| `src/software_factory/llm.py` | `LLM` protocol: `ClaudeLLM` (structured outputs) and `ScriptedLLM` (offline) |
| `src/software_factory/stations.py` | Planner, Builder and Reviewer prompts |
| `src/software_factory/gates.py` | Deterministic gates: scope, syntax, lint, tests, coverage |
| `src/software_factory/integrity.py` | The gate that rejects code able to fake its test results |
| `src/software_factory/canary.py` | The gate that breaks the tests on purpose, to check that they can fail |
| `src/software_factory/mutation.py` | Mutation testing: how many planted bugs the tests catch |
| `src/software_factory/sandbox.py` | Where gates run code: local subprocess or Docker container |
| `src/software_factory/delivery.py` | Opens a pull request for a shipped build |
| `src/software_factory/pipeline.py` | The line: retries, feedback, shipping, reporting |
| `src/software_factory/evals.py` | Eval runner, hidden-test grading and trial statistics |
| `evals/cases/` | Eval cases: spec, hidden tests, reference solution |
| `docs/DESIGN.md` | Architecture and design decisions |

## Development

```bash
pip install -e ".[dev]"
pytest          # no API key or network needed; about 3 minutes on a Windows laptop
ruff check .
mypy
```

CI runs all three on Linux (Python 3.11 and 3.12, with the Docker sandbox tests) and mypy and pytest on
Windows, for every push and pull request. It fails if test coverage drops below 90%.

## Safety

The gates **execute model-written code**. Use `--sandbox docker` for live runs:

```bash
docker build -f sandbox.Dockerfile -t software-factory-sandbox .
factory run evals/cases/intervals/spec.toml --sandbox docker
factory eval --sandbox docker
```

Every lint, test, coverage and hidden-test run then happens in a throwaway
container with no network, no environment variables from the host, a read-only
root filesystem, dropped capabilities, and memory, CPU and process limits. Only
the run's temporary workspace is mounted. A container that hits the timeout is
killed. CI builds the image and checks each of these limits with escape tests.

The default, `--sandbox local`, runs the same tools in a subprocess with a timeout, and passes on only
the environment variables Python needs to start, so tokens in your shell stay out of reach. Your
**files** don't: generated code runs as you, and can read your SSH keys, credential files and sign-ins,
and send them anywhere. It's fine for the offline demo, but it is not isolation.

## License

MIT
