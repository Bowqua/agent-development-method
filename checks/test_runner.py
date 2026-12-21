#!/usr/bin/env python3
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def sanitize(output, paths):
    for path in paths:
        output = output.replace(str(path), "<скрыто>")
    return output


def run_tests(repo, base_sha, tests, command, change_type="new"):
    repo = Path(repo).resolve()
    tests = Path(tests).resolve()
    if not (repo / ".git").exists():
        raise ValueError("repo должен быть git-репозиторием")
    if not tests.is_dir():
        raise ValueError("Каталог тестов не найден")
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "--detach", tmp, base_sha], check=True, capture_output=True, text=True)
        destination = Path(tmp) / "acceptance_tests"
        shutil.copytree(tests, destination)
        result = subprocess.run(command, cwd=tmp, shell=True, capture_output=True, text=True)
        subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", tmp], capture_output=True, text=True)
    evidence = {
        "change_type": change_type,
        "red": [{
            "command": command,
            "exit_code": result.returncode,
            "output": sanitize(result.stdout + result.stderr, [tmp, repo]),
            "recorded_by": "orchestrator",
            "sha": base_sha,
        }],
        "before": [],
        "after": [],
    }
    return evidence


def main():
    parser = argparse.ArgumentParser(description="Execute-only запуск тестов на копии коммита")
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--base", required=True)
    parser.add_argument("--tests", required=True, type=Path)
    parser.add_argument("--command", required=True)
    parser.add_argument("--change-type", default="new", choices=("new", "defect", "refactoring", "dependency", "documentation"))
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        evidence = run_tests(args.repo, args.base, args.tests, args.command, args.change_type)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Ошибка запуска: {error}")
        return 2
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for run in evidence["red"]:
        print(f"exit={run['exit_code']}; sha={run['sha']}; {run['output']}")
    return 0 if evidence["red"][0]["exit_code"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
