#!/usr/bin/env python3
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from checks_core import run_checks
from orchestrator import next_stage, record_step, scaffold, summary

CHECK_NAMES = ("request", "tests", "steps", "sensitive", "invisible", "agents", "conflicts", "impact", "worktree", "environment_init", "storage_init", "work_mode")


def common(parser):
    parser.add_argument("--repo", type=Path)
    parser.add_argument("--base")
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--skip-check", action="append", default=[], choices=CHECK_NAMES)
    parser.add_argument("--attempt", type=int, default=1, choices=(1, 2, 3))
    parser.add_argument("--approved-by")
    parser.add_argument("--approved-at")
    parser.add_argument("--skip-reason")


def main():
    parser = argparse.ArgumentParser(description="Оркестратор и проверки задачи")
    sub = parser.add_subparsers(dest="command")
    start = sub.add_parser("start")
    start.add_argument("workspace", type=Path)
    next_parser = sub.add_parser("next")
    next_parser.add_argument("workspace", type=Path)
    next_parser.add_argument("--stage", required=True, choices=("init", "after-a", "after-e", "package"))
    common(next_parser)
    holes = sub.add_parser("holes")
    holes.add_argument("workspace", type=Path)
    record = sub.add_parser("record-step")
    record.add_argument("workspace", type=Path)
    record.add_argument("step")
    record.add_argument("evidence", type=Path)
    record.add_argument("--repo", type=Path)
    record.add_argument("--base")
    gate = sub.add_parser("merge-gate")
    gate.add_argument("workspace", type=Path)
    common(gate)
    check = sub.add_parser("check")
    check.add_argument("workspace", type=Path)
    check.add_argument("--stage", choices=("init", "after-a", "after-e", "package"), default="package")
    common(check)
    args = parser.parse_args()
    try:
        if args.command == "start":
            workspace = scaffold(args.workspace)
            print(f"Рабочая папка создана: {workspace}")
            return 0
        if args.command == "next":
            result = next_stage(args.workspace, args.stage, args.repo, args.base, args.skip_check, args.attempt, args.approved_by, args.approved_at, args.skip_reason)
        elif args.command == "holes":
            print(summary(args.workspace))
            return 0
        elif args.command == "record-step":
            record_step(args.workspace, args.step, args.evidence, args.repo, args.base)
            print(f"Шаг {args.step} записан")
            return 0
        elif args.command == "merge-gate":
            result = run_checks(args.workspace, "package", args.repo, args.base, args.history, args.skip_check, args.attempt, args.approved_by, args.approved_at, args.skip_reason)
        else:
            result = run_checks(args.workspace, args.stage, args.repo, args.base, args.history, args.skip_check, args.attempt, args.approved_by, args.approved_at, args.skip_reason)
    except (OSError, ValueError) as error:
        print(f"Ошибка проверки: {error}")
        return 2
    for check_result in result["checks"]:
        for error in check_result["errors"]:
            print(f"{check_result['name']}: {error}")
    print("Проверки пройдены" if result["passed"] else "Есть непройденные проверки")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
