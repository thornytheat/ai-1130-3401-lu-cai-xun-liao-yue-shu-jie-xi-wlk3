from argparse import ArgumentParser
from pathlib import Path
import json
import sys

from .comparison import compare
from .documents import SCENARIOS, read_file, read_scenario, read_stream
from .receipt import verify
from .workflow import STAGES, WorkflowError, compare_reviews, probe, review_slip, run


def _values(source, fallback="regular"):
    return (
        read_stream(sys.stdin)
        if source == "-"
        else read_file(Path(source))
        if source
        else read_scenario(fallback)
    )


def decision(args):
    return run(
        _values(args.input, args.case), stop_at=args.stop_at, summary=args.summary
    )


def parser():
    cli = ArgumentParser(prog="alloy_query", description="铝材询料约束解析")
    sub = cli.add_subparsers(dest="command", required=True)
    action = sub.add_parser(
        "qualify-inquiry", help="运行含牌号和调质的铝型材询价短句裁决"
    )
    case = action.add_mutually_exclusive_group()
    case.add_argument("--case", choices=SCENARIOS, default="regular")
    case.add_argument("--input")
    action.add_argument("--stop-at", choices=STAGES)
    action.add_argument("--summary", action="store_true")
    review = sub.add_parser("inspect")
    review.add_argument("stage", choices=STAGES)
    review.add_argument("--input", type=Path)
    check = sub.add_parser("verify")
    check.add_argument("receipt", type=Path)
    check.add_argument("--input", type=Path)
    amend = sub.add_parser("compare")
    amend.add_argument("original", type=Path)
    amend.add_argument("amendment", type=Path)
    slip = sub.add_parser("review", help="生成技术复核单并回到原句对账")
    slip_case = slip.add_mutually_exclusive_group()
    slip_case.add_argument("--case", choices=SCENARIOS, default="regular")
    slip_case.add_argument("--input")
    follow = sub.add_parser("review-compare", help="比较补充前后的复核单，确认只减不增")
    follow.add_argument("original", type=Path)
    follow.add_argument("amendment", type=Path)
    return cli


def main(argv=None):
    task = parser().parse_args(argv)
    try:
        match task.command:
            case "qualify-inquiry":
                result = decision(task)
            case "inspect":
                result = probe(
                    task.stage, read_file(task.input) if task.input else None
                )
            case "compare":
                result = compare(read_file(task.original), read_file(task.amendment))
            case "verify":
                result = verify(
                    read_file(task.receipt),
                    read_file(task.input) if task.input else None,
                )
            case "review":
                result = review_slip(_values(task.input, task.case))
            case "review-compare":
                result = compare_reviews(
                    read_file(task.original), read_file(task.amendment)
                )
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, TypeError, KeyError) as exc:
        problem = exc.payload if isinstance(exc, WorkflowError) else str(exc)
        print(json.dumps({"error": problem}, ensure_ascii=False), file=sys.stderr)
        return 2
    return int(task.command == "verify" and not result["valid"])


if __name__ == "__main__":
    raise SystemExit(main())
