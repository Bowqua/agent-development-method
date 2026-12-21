import json
import re
import subprocess
from pathlib import Path

from checks_core import run_checks, STAGE_STEPS

STAGES = ("init", "after-a", "after-e", "package")
STEP_FOR_STAGE = {"init": "0", "after-a": "A", "after-e": "E", "package": "Z"}


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def scaffold(workspace):
    workspace = Path(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    defaults = {
        "request.txt": "",
        "requirements.json": [],
        "evidence.json": {"change_type": "new", "red": []},
        "impact.json": {"answers": [], "files": []},
        "steps.json": [{"step": step, "status": "pending"} for step in ("0", "A", "B", "V", "G", "D", "E", "J", "Z")],
        "mode.json": {"mode": "closed", "work_mode": ""},
        "environment.json": {"commands": []},
        "storage.json": {"remote": ""},
        "orchestration.json": {"stage": "init", "commits": []},
        "conflicts.md": "# Дыры\n",
    }
    for name, value in defaults.items():
        path = workspace / name
        if not path.exists():
            if isinstance(value, str):
                path.write_text(value, encoding="utf-8")
            else:
                write_json(path, value)
    (workspace / "tests").mkdir(exist_ok=True)
    (workspace / "runs").mkdir(exist_ok=True)
    return workspace


def next_stage(workspace, stage, repo=None, base=None, skip=None, attempt=1, approved_by=None, approved_at=None, skip_reason=None):
    workspace = Path(workspace)
    result = run_checks(workspace, stage, repo, base, skip=skip, attempt=attempt, approved_by=approved_by, approved_at=approved_at, skip_reason=skip_reason)
    if not result["passed"]:
        return result
    evidence = workspace / "runs" / f"{result['stage']}.json"
    write_json(evidence, result)
    steps_path = workspace / "steps.json"
    steps = json.loads(steps_path.read_text(encoding="utf-8"))
    completed_steps = set(STAGE_STEPS.get(stage, ["0"]))
    ordered_steps = ["0", "A", "B", "V", "G", "D", "E", "J", "Z"]
    current_step = STEP_FOR_STAGE[stage]
    completed_steps.update(ordered_steps[:ordered_steps.index(current_step) + 1])
    for step in steps:
        if step.get("step") in completed_steps:
            step["status"] = "done"
            step["evidence"] = str(evidence.relative_to(workspace))
            step["exit_code"] = 0
            step["command"] = f"checks/run.py next --stage {stage}"
            if repo and base:
                step["sha"] = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    write_json(steps_path, steps)
    orchestration_path = workspace / "orchestration.json"
    orchestration = json.loads(orchestration_path.read_text(encoding="utf-8"))
    if repo and base:
        sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
        if sha not in orchestration["commits"]:
            orchestration["commits"].append(sha)
    current = STAGES.index(stage)
    orchestration["stage"] = STAGES[min(current + 1, len(STAGES) - 1)]
    write_json(orchestration_path, orchestration)
    return result


def record_step(workspace, step_id, evidence, repo=None, base=None):
    workspace = Path(workspace)
    evidence_path = Path(evidence)
    if not evidence_path.is_file():
        raise ValueError(f"Файл доказательства не найден: {evidence_path}")
    steps_path = workspace / "steps.json"
    steps = json.loads(steps_path.read_text(encoding="utf-8"))
    for step in steps:
        if step.get("step") == step_id:
            step["status"] = "done"
            step["evidence"] = str(evidence_path)
            step["command"] = "independent-review"
            if repo and base:
                step["sha"] = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
            break
    else:
        raise ValueError(f"Неизвестный шаг: {step_id}")
    write_json(steps_path, steps)


def summary(workspace):
    workspace = Path(workspace)
    text = (workspace / "conflicts.md").read_text(encoding="utf-8")
    groups = {}
    for match in re.finditer(r"(?m)^## (К-\d+)\. (.+)$", text):
        start = match.start()
        next_match = re.search(r"(?m)^## К-\d+\. ", text[match.end():])
        end = match.end() + next_match.start() if next_match else len(text)
        body = text[start:end]
        fields = {field: (re.search(rf"(?m)^{field}:\s*(.+)$", body).group(1) if re.search(rf"(?m)^{field}:\s*(.+)$", body) else "") for field in ("Тип", "Критичность", "Дата открытия", "Владелец", "Следующий шаг", "Срок", "Статус", "Решение")}
        if fields["Статус"] == "принят как факт":
            continue
        owner = fields["Владелец"] or "не назначен"
        groups.setdefault(owner, []).append((match.group(1), match.group(2), fields))
    lines = []
    for owner, items in sorted(groups.items()):
        lines.append(f"{owner}:")
        for identifier, title, fields in items:
            lines.append(f"- {identifier} {title} — {fields['Следующий шаг']}")
    return "\n".join(lines) if lines else "Открытых дыр нет"
