#!/usr/bin/env python3
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from checks_core import run_checks


def main():
    parser = argparse.ArgumentParser(description="Проверки задачи по методике")
    parser.add_argument("workspace", type=Path, help="Каталог задачи в projects/<проект>/tasks/<задача>/")
    parser.add_argument("--stage", choices=("init", "after-a", "after-e", "package"), default="package")
    parser.add_argument("--repo", type=Path, help="Git-репозиторий проекта")
    parser.add_argument("--base", help="SHA исходного состояния")
    parser.add_argument("--history", action="store_true", help="Проверить также историю git")
    args = parser.parse_args()
    try:
        result = run_checks(args.workspace, args.stage, args.repo, args.base, args.history)
    except (OSError, ValueError) as error:
        print(f"Ошибка проверки: {error}")
        return 2
    for check in result["checks"]:
        for error in check["errors"]:
            print(f"{check['name']}: {error}")
    print("Проверки пройдены" if result["passed"] else "Есть непройденные проверки")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
