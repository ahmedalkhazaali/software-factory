"""`factory run SPEC` sends one spec down the line; `factory eval SUITE` measures the line."""

from __future__ import annotations

import argparse
import io
import sys
from collections.abc import Callable
from pathlib import Path

from .baseline import OneCall
from .demo import demo_llm, demo_one_call
from .llm import DEFAULT_MODEL, LLM, PRICES, Budget, ClaudeLLM, check_credentials
from .pipeline import Factory
from .sandbox import Runner, make_runner
from .spec import Spec


def _line_options(p: argparse.ArgumentParser, out: str) -> None:
    p.add_argument("--out", type=Path, default=Path(out), help="output directory")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh"])
    p.add_argument("--max-attempts", type=int, default=3)
    p.add_argument("--min-coverage", type=int, default=80, help="coverage gate threshold, %%")
    p.add_argument("--mutants", type=int, default=30,
                   help="bugs to plant to measure the acceptance tests (0: skip)")
    p.add_argument("--min-mutation-score", type=int, default=None,
                   help="require the tests to catch this %% of planted bugs")
    p.add_argument("--harden-rounds", type=int, default=2,
                   help="times the Planner may strengthen weak tests before a rejection")
    p.add_argument("--max-cost", type=float, default=None, metavar="USD",
                   help="stop before the next model call once this much is spent, in total")
    p.add_argument("--sandbox", choices=["local", "docker"], default="local",
                   help="where gates run generated code (docker: isolated container)")
    p.add_argument("--demo", action="store_true",
                   help="replay the canned slugify run; no API calls")


def _budget(args: argparse.Namespace) -> Budget | None:
    if args.max_cost is None:
        return None
    if not args.demo and args.model not in PRICES:
        raise ValueError(f"--max-cost needs a listed price, and {args.model} has none in llm.py")
    return Budget(args.max_cost)


def _llm(args: argparse.Namespace, budget: Budget | None, demo: Callable[[], LLM]) -> LLM:
    llm = demo() if args.demo else ClaudeLLM(model=args.model, effort=args.effort)
    return budget.wrap(llm) if budget else llm


def _factory(
    args: argparse.Namespace, runner: Runner, budget: Budget | None, on_event=print
) -> Factory:
    llm = _llm(args, budget, demo_llm)
    return Factory(llm, max_attempts=args.max_attempts, min_coverage=args.min_coverage,
                   mutants=args.mutants, min_mutation=args.min_mutation_score,
                   harden_rounds=args.harden_rounds,
                   runner=runner, on_event=on_event)


def _run(args: argparse.Namespace) -> int:
    if args.pr:
        from . import delivery

        delivery.check(Path.cwd())
    spec = Spec.from_toml(args.spec)
    if not args.demo:
        check_credentials()
    report = _factory(args, make_runner(args.sandbox), _budget(args)).run(spec, args.out)
    print(report.usage())
    print(f"report: {args.out / 'factory-report.json'}")
    if report.error:
        print(report.error, file=sys.stderr)
    if report.status != "shipped":
        return 1
    if args.pr:
        url = delivery.open_pull_request(report, args.out, Path.cwd(), args.pr)
        print(f"pull request: {url}")
    return 0


def _eval(args: argparse.Namespace) -> int:
    from .evals import plan_k, run_suite, summarize

    if args.demo and args.only != ["slugify"]:
        sys.exit("--demo has a canned run for slugify only: add --only slugify")
    k = plan_k(args.trials, args.k)
    if not args.demo:
        check_credentials()
    sandbox, budget = make_runner(args.sandbox), _budget(args)
    results = run_suite(lambda: _factory(args, sandbox, budget, on_event=lambda _m: None),
                        args.suite, args.out, args.only, on_event=print, runner=sandbox,
                        trials=args.trials,
                        make_baseline=(lambda: OneCall(_llm(args, budget, demo_one_call)))
                        if args.baseline else None)
    print()
    if args.demo:
        print("Canned answers: this shows the report, and measures nothing.\n")
    print(summarize(results, k))
    print(f"\nreport: {args.out / 'eval-report.json'}")
    return 0 if results and all(r.hidden_passed for r in results if r.arm == "factory") else 1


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
    ev.add_argument("--trials", type=int, default=1, help="independent runs of each case")
    ev.add_argument("--baseline", action="store_true",
                    help="also answer each case with a single model call, and compare")
    ev.add_argument("--k", type=int, default=None,
                    help="k for pass@k and pass^k (default: 3, or --trials if that is lower)")
    _line_options(ev, "eval-runs")

    args = parser.parse_args(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):  # an error message may not fit a legacy code page
        sys.stdout.reconfigure(errors="backslashreplace")
    try:
        return _run(args) if args.command == "run" else _eval(args)
    except (RuntimeError, ValueError, OSError) as e:  # a bad spec or option, Docker missing...
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
