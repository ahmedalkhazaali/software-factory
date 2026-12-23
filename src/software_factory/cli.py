"""`factory run SPEC` sends one spec down the line; `factory eval SUITE` measures the line."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .llm import DEFAULT_MODEL
from .pipeline import Factory
from .sandbox import Runner, make_runner
from .spec import Spec

# Below this the tests barely constrain the code, or the build has found a way to switch them off.
MIN_MUTATION_SCORE = 50


def _line_options(p: argparse.ArgumentParser, out: str) -> None:
    p.add_argument("--out", type=Path, default=Path(out), help="output directory")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh"])
    p.add_argument("--max-attempts", type=int, default=3)
    p.add_argument("--min-coverage", type=int, default=80, help="coverage gate threshold, %%")
    p.add_argument("--mutants", type=int, default=30,
                   help="bugs to plant to measure the acceptance tests (0: skip)")
    p.add_argument("--min-mutation-score", type=int, default=None,
                   help="require the tests to catch this %% of planted bugs "
                        f"(default: {MIN_MUTATION_SCORE}; 0: only measure)")
    p.add_argument("--harden-rounds", type=int, default=2,
                   help="times the Planner may strengthen weak tests before a rejection")
    p.add_argument("--sandbox", choices=["local", "docker"], default="local",
                   help="where gates run generated code (docker: isolated container)")
    p.add_argument("--demo", action="store_true",
                   help="replay the canned slugify run; no API calls")


def _factory(args: argparse.Namespace, runner: Runner, on_event=print) -> Factory:
    if args.demo:
        from .demo import demo_llm

        llm = demo_llm()
    else:
        from .llm import ClaudeLLM

        llm = ClaudeLLM(model=args.model, effort=args.effort)
    if args.min_mutation_score is None and args.mutants > 0:
        args.min_mutation_score = MIN_MUTATION_SCORE
    return Factory(llm, max_attempts=args.max_attempts, min_coverage=args.min_coverage,
                   mutants=args.mutants, min_mutation=args.min_mutation_score,
                   harden_rounds=args.harden_rounds,
                   runner=runner, on_event=on_event)


def _run(args: argparse.Namespace) -> int:
    report = _factory(args, make_runner(args.sandbox)).run(Spec.from_toml(args.spec), args.out)
    print(f"report: {args.out / 'factory-report.json'}")
    if report.error:
        print(report.error, file=sys.stderr)
    if report.status != "shipped":
        return 1
    if args.pr:
        from .delivery import open_pull_request

        print(f"pull request: {open_pull_request(report, args.out, Path.cwd(), args.pr)}")
    return 0


def _eval(args: argparse.Namespace) -> int:
    from .evals import run_suite, summarize

    if args.demo and args.only != ["slugify"]:
        sys.exit("--demo has a canned run for slugify only: add --only slugify")
    sandbox = make_runner(args.sandbox)
    results = run_suite(lambda: _factory(args, sandbox, on_event=lambda _m: None),
                        args.suite, args.out, args.only, on_event=print, runner=sandbox)
    print()
    print(summarize(results, None if args.demo else args.model))
    print(f"\nreport: {args.out / 'eval-report.json'}")
    return 0 if results and all(r.hidden_passed for r in results) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="factory", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="build a spec into tested, reviewed code")
    run.add_argument("spec", type=Path, help="path to a .toml spec")
    _line_options(run, "build")
    run.add_argument(
        "--pr", metavar="DEST",
        help="also commit the build to DEST in this git repo on a new branch and open a PR",
    )

    ev = sub.add_parser("eval", help="run a suite of cases and grade them on hidden tests")
    ev.add_argument("suite", type=Path, nargs="?", default=Path("evals/cases"))
    ev.add_argument("--only", nargs="+", metavar="CASE", help="run only these cases")
    _line_options(ev, "eval-runs")

    args = parser.parse_args(argv)
    try:
        return _run(args) if args.command == "run" else _eval(args)
    except RuntimeError as e:  # setup problems, e.g. Docker or the sandbox image missing
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
