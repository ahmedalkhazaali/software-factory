# Software Factory

An **agentic software factory** in Python. You write a short spec; a line of
Claude-powered stations plans the work, writes acceptance tests, builds the code,
and reviews it. Deterministic quality gates sit between the stations, and nothing
ships until every gate passes.

```
spec.toml ─► Planner ─► Builder ─► scope ─► syntax ─► lint ─► tests ─► coverage ─► Reviewer ─► build/ or PR
             (tests)       ▲                                                          │
                           └──────────────────── failure feedback ◄──────────────────┘
```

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

# Offline: replays a canned run. Attempt 1 has a real bug, the tests gate catches it,
# and the feedback loop fixes it on attempt 2.
factory run evals/cases/slugify/spec.toml --demo --out build/slugify

# Live, with Claude
ant auth login            # or set ANTHROPIC_API_KEY
factory run evals/cases/rate_limiter/spec.toml --out build/rate_limiter
```

Each run writes the shipped code plus `factory-report.json`, which records every
attempt, each gate's verdict, token usage and timing.

Deliver as a pull request instead (run inside a git repo with a GitHub remote; needs `gh`):

```bash
factory run evals/cases/rate_limiter/spec.toml --pr generated/rate_limiter
```

The build is committed on a new `factory/<spec>-<time>` branch in a temporary git
worktree, so your checkout is untouched, and the PR description is the run's gate table.

## Quality gates

| Gate | Checks | Tool |
|---|---|---|
| scope | The Builder wrote exactly the planned modules: no tests, no stray or unsafe paths | Python |
| syntax | Every file compiles | `compile()` |
| lint | Real bugs: undefined names, unused imports, bugbear patterns | ruff |
| tests | The Planner's acceptance tests pass | pytest |
| coverage | Tests exercise at least 80% of the code (`--min-coverage`) | coverage.py |
| review | A separate Claude call approves the code | Claude |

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
```

Each case in `evals/cases/<name>/` has a `spec.toml`, **hidden tests** the factory
never sees, and a reference solution. A run that ships is graded again on the
hidden tests. That catches the failure the factory can't see itself: a Planner
whose acceptance tests are too weak, so a wrong build passes every gate. The
summary reports ship rate, hidden-test pass rate, attempts, tokens and estimated
cost. Run it before and after changing a prompt, model or gate to see whether the
change helped. CI checks that every reference solution passes its own hidden
tests, and that the hidden tests catch **every** planted bug in the reference, so
the suite itself stays sound. That second check found two gaps in the hidden tests
(nothing tested a slug exactly at its length limit, or a fractional rate limit),
now covered. The summary also reports each build's test strength.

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
| `src/software_factory/mutation.py` | Mutation testing: how many planted bugs the tests catch |
| `src/software_factory/sandbox.py` | Where gates run code: local subprocess or Docker container |
| `src/software_factory/delivery.py` | Opens a pull request for a shipped build |
| `src/software_factory/pipeline.py` | The line: retries, feedback, shipping, reporting |
| `src/software_factory/evals.py` | Eval runner and hidden-test grading |
| `evals/cases/` | Eval cases: spec, hidden tests, reference solution |
| `docs/DESIGN.md` | Architecture and design decisions |

## Development

```bash
pytest          # no API key or network needed
ruff check .
```

CI runs both on Python 3.11 and 3.12 for every push and pull request.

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

The default, `--sandbox local`, runs the same tools in a subprocess with a
timeout and without `ANTHROPIC*` variables. It's fine for the offline demo,
but it is not isolation.

## License

MIT
