"""`factory run SPEC` - send a spec down the line."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .llm import DEFAULT_MODEL
from .pipeline import Factory
from .spec import Spec


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="factory", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="build a spec into tested, reviewed code")
    run.add_argument("spec", type=Path, help="path to a .toml spec")
    run.add_argument("--out", type=Path, default=Path("build"), help="output directory")
    run.add_argument("--model", default=DEFAULT_MODEL)
    run.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh"])
    run.add_argument("--max-attempts", type=int, default=3)
    run.add_argument("--demo", action="store_true", help="replay a canned run; no API calls")
    args = parser.parse_args(argv)

    spec = Spec.from_toml(args.spec)
    if args.demo:
        from .demo import demo_llm

        llm = demo_llm()
    else:
        from .llm import ClaudeLLM

        llm = ClaudeLLM(model=args.model, effort=args.effort)

    factory = Factory(llm, max_attempts=args.max_attempts, on_event=print)
    report = factory.run(spec, args.out)
    print(f"report: {args.out / 'factory-report.json'}")
    if report.error:
        print(report.error, file=sys.stderr)
    return 0 if report.status == "shipped" else 1


if __name__ == "__main__":
    sys.exit(main())
