# Software Factory

An **agentic software factory** in Python. You write a short spec; a line of
Claude-powered stations plans the work, writes acceptance tests, builds the code,
and reviews it. Deterministic quality gates sit between the stations, and nothing
ships until every gate passes.

```
spec.toml ──► Planner ──► Builder ──► scope ─► syntax ─► tests ─► Reviewer ──► build/
               (tests)        ▲                                       │
                              └──────── failure feedback ◄────────────┘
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
pip install -e ".[dev]"

# Offline: replays a canned run. Attempt 1 has a real bug, the tests gate catches it,
# and the feedback loop fixes it on attempt 2.
factory run examples/specs/slugify.toml --demo --out build/slugify

# Live, with Claude
ant auth login            # or set ANTHROPIC_API_KEY
factory run examples/specs/rate_limiter.toml --out build/rate_limiter
```

Each run writes the shipped code plus `factory-report.json`, which records every
attempt, each gate's verdict, token usage and timing.

## Writing a spec

```toml
name = "slugify"
goal = "A function that turns arbitrary text into a URL slug."
requirements = [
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
| `src/software_factory/gates.py` | Deterministic gates: scope, syntax, tests |
| `src/software_factory/pipeline.py` | The line: retries, feedback, shipping, reporting |
| `docs/DESIGN.md` | Architecture and design decisions |

## Development

```bash
pytest          # no API key or network needed
ruff check .
```

CI runs both on Python 3.11 and 3.12 for every push and pull request.

## Safety

The tests gate **executes model-written code**. It runs in a temporary directory
with a timeout and without `ANTHROPIC*` environment variables, but that is not a
sandbox. Run live builds inside a container (see `Dockerfile`).

## License

MIT
