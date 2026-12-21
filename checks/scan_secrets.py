#!/usr/bin/env python3
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from checks_core import check_sensitive


def main():
    parser = argparse.ArgumentParser(description="Поиск критических данных без вывода значений")
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--repo", type=Path)
    parser.add_argument("--base")
    parser.add_argument("--history", action="store_true")
    args = parser.parse_args()
    try:
        findings = check_sensitive(args.workspace, args.repo, args.base, args.history)
    except (OSError, ValueError) as error:
        print(f"Ошибка сканирования: {error}")
        return 2
    for finding in findings:
        print(finding)
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
