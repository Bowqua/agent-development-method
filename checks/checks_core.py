import json
import re
import subprocess
import unicodedata
import hashlib
import shutil
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from check_test_tree import compare_snapshot

TEXT_SUFFIXES = {".md", ".txt", ".json", ".py", ".yaml", ".yml"}
AGENT_TERMS = re.compile(r"агент|методик|пакет|claude|gemini|codex|deepseek|kimi", re.IGNORECASE)
SECRET_ASSIGNMENT = re.compile(r"(?i)(password|passwd|token|secret|api[_-]?key|private[_-]?key)\s*[:=]\s*([^\s#]+)")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PEM = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")
PHONE = re.compile(r"(?<!\d)(?:\+7|8)[\s(]?\d{3}[)\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}(?!\d)")
CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
INN = re.compile(r"(?<!\d)\d{10}(?!\d)|(?<!\d)\d{12}(?!\d)")
SNILS = re.compile(r"(?<!\d)\d{3}[\s-]?\d{3}[\s-]?\d{3}[\s-]?\d{2}(?!\d)")
QUESTION_IDS = [str(index) for index in range(1, 9)]
STAGE_STEPS = {
    "after-a": ["0"],
    "after-e": ["0", "A"],
    "package": ["0", "A", "B", "V", "G", "D", "E", "J"],
}


def normalize(value):
    value = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    return " ".join(re.sub(r"[^\w]+", " ", value, flags=re.UNICODE).split())


def luhn(value):
    digits = [int(char) for char in value if char.isdigit()]
    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def inn_valid(value):
    digits = [int(char) for char in value]
    if len(digits) == 10:
        weights = [2, 4, 10, 3, 5, 9, 4, 6, 8]
        return sum(a * b for a, b in zip(weights, digits)) % 11 % 10 == digits[-1]
    if len(digits) == 12:
        first = sum(a * b for a, b in zip([7, 2, 4, 10, 3, 5, 9, 4, 6, 8], digits)) % 11 % 10
        second = sum(a * b for a, b in zip([3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8], digits)) % 11 % 10
        return first == digits[-2] and second == digits[-1]
    return False


def snils_valid(value):
    digits = [int(char) for char in value]
    number = int("".join(map(str, digits[:9])))
    return number > 1001998 and number % 101 == int("".join(map(str, digits[9:])))


def split_request(text):
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", text) if part.strip()]


def load_json(path, default=None):
    return json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).is_file() else default


def check_request(workspace, stage="package"):
    workspace = Path(workspace)
    errors = []
    request_path = workspace / "request.txt"
    requirements_path = workspace / "requirements.json"
    if not request_path.is_file() or not requirements_path.is_file():
        return ["Нет request.txt или requirements.json"]
    request = request_path.read_text(encoding="utf-8")
    requirements = load_json(requirements_path, [])
    if not isinstance(requirements, list) or not requirements:
        return ["requirements.json должен содержать непустой список"]
    package_path = workspace / "package.md"
    if stage == "package" and not package_path.is_file():
        return ["Нет package.md с итогами требований"]
    package_text = package_path.read_text(encoding="utf-8") if package_path.is_file() else ""
    remaining = list(split_request(request))
    for requirement in requirements:
        source = requirement.get("source", "").strip()
        criterion = requirement.get("criterion", requirement.get("result", "")).strip()
        if not source or not criterion:
            errors.append(f"{requirement.get('id', '<без ID>')}: нет источника или критерия")
            continue
        if stage == "package" and not requirement.get("result", "").strip():
            errors.append(f"{requirement['id']}: нет итога")
        if stage == "package" and requirement["id"] not in package_text:
            errors.append(f"{requirement['id']}: нет итога в package.md")
        normalized_source = normalize(source)
        matched = False
        for sentence in list(remaining):
            if normalized_source in normalize(sentence):
                remaining.remove(sentence)
                matched = True
                break
        if not matched:
            errors.append(f"{requirement.get('id', '<без ID>')}: источник не найден в запросе")
        if requirement.get("restored") and stage in {"after-a", "after-e"}:
            impact = load_json(workspace / "impact.json", {})
            has_yes = any(answer.get("answer") == "yes" for answer in impact.get("answers", []))
            if has_yes and not requirement.get("approved_by"):
                errors.append(f"{requirement.get('id', '<без ID>')}: восстановленный критерий не подтверждён человеком до тестов")
    errors.extend(f"Запрос без Т-N: {sentence}" for sentence in remaining)
    return errors


def check_work_mode(workspace):
    mode = load_json(Path(workspace) / "mode.json", {})
    if mode.get("work_mode") not in {"пачкой", "по шагам"}:
        return ["Не записан режим работы: пачкой или по шагам"]
    return []


def check_steps(workspace, stage):
    if stage == "init":
        return []
    workspace = Path(workspace)
    path = workspace / "steps.json"
    if not path.is_file():
        return ["Нет steps.json с отметками шагов"]
    steps = load_json(path, [])
    if not isinstance(steps, list):
        return ["steps.json должен содержать список шагов"]
    required = STAGE_STEPS[stage]
    by_id = {step.get("step"): step for step in steps}
    errors = []
    for step_id in required:
        step = by_id.get(step_id)
        if not step:
            errors.append(f"Шаг {step_id} не отмечен")
            continue
        status = step.get("status")
        if status == "done":
            evidence = step.get("evidence")
            if not evidence:
                errors.append(f"Шаг {step_id}: нет доказательства")
                continue
            evidence_path = (workspace / evidence).resolve()
            try:
                evidence_path.relative_to(workspace.resolve())
            except ValueError:
                errors.append(f"Шаг {step_id}: доказательство за пределами рабочей папки")
                continue
            if not evidence_path.is_file():
                errors.append(f"Шаг {step_id}: файл доказательства не существует")
            if step.get("exit_code") is not None and step.get("exit_code") != 0:
                errors.append(f"Шаг {step_id}: проверка завершилась кодом {step['exit_code']}")
            if step.get("command") and not step.get("sha"):
                errors.append(f"Шаг {step_id}: у прогона нет SHA")
        elif status == "not_applicable":
            if not step.get("reason"):
                errors.append(f"Шаг {step_id}: нет причины неприменимости")
        else:
            errors.append(f"Шаг {step_id}: недопустимый статус {status}")
    return errors


def check_tests(workspace):
    workspace = Path(workspace)
    evidence_path = workspace / "evidence.json"
    if not evidence_path.is_file():
        return ["Нет evidence.json с доказательствами проверок"]
    evidence = load_json(evidence_path, {})
    change_type = evidence.get("change_type", "new")
    if change_type == "documentation":
        return []
    errors = []
    if change_type in {"new", "defect"}:
        red = evidence.get("red", [])
        if not red:
            errors.append("Нет красного результата на старом поведении")
        for index, run in enumerate(red):
            if run.get("exit_code", 0) == 0 or not run.get("output"):
                errors.append(f"Красный прогон {index + 1} не доказан")
            if not run.get("recorded_by") or run.get("recorded_by") != "orchestrator":
                errors.append(f"Красный прогон {index + 1} не записан оркестратором")
    else:
        for key in ("before", "after"):
            runs = evidence.get(key, [])
            if not runs or any(run.get("exit_code") != 0 for run in runs):
                errors.append(f"Проверки {key} не прошли")
    manifest = workspace / "test-manifest.json"
    tests = workspace / "tests"
    if not manifest.is_file():
        errors.append("Нет test-manifest.json")
    else:
        differences = compare_snapshot(tests, manifest)
        if any(differences.values()):
            errors.append(f"Дерево тестов изменилось: {differences}")
    return errors


def luhn_or_placeholder(value):
    return value.lower() in {"<...>", "...", "example", "placeholder", "null"}


def sensitive_matches(text, path="<text>"):
    findings = []
    for line_number, line in enumerate(text.splitlines(), 1):
        for match in SECRET_ASSIGNMENT.finditer(line):
            if not luhn_or_placeholder(match.group(2)):
                findings.append(f"{path}:{line_number}:секрет")
        if EMAIL.search(line):
            findings.append(f"{path}:{line_number}:email")
        if PEM.search(line):
            findings.append(f"{path}:{line_number}:ключ")
        if PHONE.search(line):
            findings.append(f"{path}:{line_number}:телефон")
        for match in CARD.finditer(line):
            if luhn(match.group(0)):
                findings.append(f"{path}:{line_number}:карта")
                break
        for match in INN.finditer(line):
            if inn_valid(match.group(0)):
                findings.append(f"{path}:{line_number}:ИНН")
        for match in SNILS.finditer(line):
            if snils_valid(match.group(0)):
                findings.append(f"{path}:{line_number}:СНИЛС")
    return findings


def check_sensitive(workspace, repo=None, base=None, history=False):
    history_repo = repo or workspace
    if shutil.which("gitleaks"):
        result = subprocess.run(["gitleaks", "detect", "--no-git", "-s", str(workspace)], capture_output=True, text=True)
        findings = [] if result.returncode == 0 else ["gitleaks: обнаружены потенциальные секреты"]
        if history:
            result = subprocess.run(
                ["gitleaks", "detect", "-s", str(history_repo), "--log-opts=--all"],
                capture_output=True, text=True,
            )
            if result.returncode:
                findings.append("gitleaks: история Git не прошла проверку")
        return findings
    findings = []
    workspace = Path(workspace)
    for path in sorted(workspace.rglob("*")):
        if path.is_file() and path.suffix in TEXT_SUFFIXES:
            findings.extend(sensitive_matches(path.read_text(encoding="utf-8"), str(path.relative_to(workspace))))
    if repo and base:
        diff = subprocess.run(["git", "-C", str(repo), "diff", "--unified=0", f"{base}...HEAD"], capture_output=True, text=True, check=True).stdout
        added = "\n".join(line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))
        findings.extend(sensitive_matches(added, "diff"))
    if history:
        log = subprocess.run(
            ["git", "-C", str(history_repo), "log", "--format=%B", "-p", "--all"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if log.returncode:
            raise ValueError("Не удалось прочитать историю Git. Проверьте путь к репозиторию.")
        findings.extend(sensitive_matches(log.stdout, "history"))
    return findings


def agent_pattern(workspace):
    configured = load_json(Path(workspace) / "mode.json", {}).get("agent_terms")
    if configured:
        return re.compile("|".join(re.escape(term) for term in configured), re.IGNORECASE)
    return AGENT_TERMS


def check_invisible(workspace, repo=None, base=None):
    if not repo or not base:
        return []
    workspace = Path(workspace)
    errors = []
    branch = subprocess.run(["git", "-C", str(repo), "branch", "--show-current"], capture_output=True, text=True, check=True).stdout.strip()
    pattern = agent_pattern(workspace)
    if pattern.search(branch):
        errors.append("Ветка содержит признак агента")
    commits = subprocess.run(["git", "-C", str(repo), "log", "--format=%B", f"{base}..HEAD"], capture_output=True, text=True, check=True).stdout
    if pattern.search(commits):
        errors.append("Коммит содержит признак агента")
    mode = load_json(workspace / "mode.json", {})
    expected = mode.get("expected_author")
    if expected:
        authors = subprocess.run(["git", "-C", str(repo), "log", "--format=%an|%ae", f"{base}..HEAD"], capture_output=True, text=True, check=True).stdout.splitlines()
        expected_pair = f"{expected.get('name')}|{expected.get('email')}"
        if any(author != expected_pair for author in authors):
            errors.append("Автор коммита не совпадает с разрешённым")
    changed = subprocess.run(["git", "-C", str(repo), "diff", "--name-only", f"{base}...HEAD"], capture_output=True, text=True, check=True).stdout.splitlines()
    if mode.get("mode", "closed") == "closed":
        forbidden = [path for path in changed if path == "AGENTS.md" or path in {"CLAUDE.md", "GEMINI.md"} or path.startswith(("method/", "projects/"))]
        if forbidden:
            errors.append(f"Файлы методики в проекте: {forbidden}")
    diff = subprocess.run(["git", "-C", str(repo), "diff", "--unified=0", f"{base}...HEAD"], capture_output=True, text=True, check=True).stdout
    added = "\n".join(line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))
    if pattern.search(added):
        errors.append("Diff содержит признак агента")
    mr_path = workspace / "mr.json"
    if mr_path.is_file() and pattern.search(mr_path.read_text(encoding="utf-8")):
        errors.append("Описание MR содержит признак агента")
    return errors


def check_agents(workspace, repo=None):
    workspace = Path(workspace)
    mode = load_json(workspace / "mode.json", {})
    if mode.get("mode", "closed") != "open":
        return []
    if not repo:
        return ["Открытый режим: нет репозитория для проверки AGENTS.md"]
    baseline_path = workspace / "agents-baseline.json"
    if not baseline_path.is_file():
        return ["Открытый режим: нет agents-baseline.json"]
    baseline = load_json(baseline_path, {})
    agents_path = Path(repo) / "AGENTS.md"
    if not agents_path.is_file():
        return ["В репозитории проекта нет AGENTS.md"]
    current_text = agents_path.read_text(encoding="utf-8")
    current_hash = hashlib.sha256(current_text.encode("utf-8")).hexdigest()
    errors = []
    if current_hash != baseline.get("sha256"):
        errors.append("AGENTS.md изменился с последнего подтверждения; нужен разбор изменений")
    normalized = normalize(current_text)
    for rule in baseline.get("protected_rules", []):
        if normalize(rule) not in normalized:
            errors.append(f"Из AGENTS.md исчезло защищённое правило: {rule}")
    return errors


def check_conflicts(workspace):
    workspace = Path(workspace)
    path = workspace / "conflicts.md"
    if not path.is_file():
        return ["Нет conflicts.md"]
    text = path.read_text(encoding="utf-8")
    matches = list(re.finditer(r"(?m)^## (К-\d+\. .+)$", text))
    if not matches:
        return ["В conflicts.md нет карточек дыр"]
    errors = []
    required = ("Тип", "Критичность", "Дата открытия", "Владелец", "Следующий шаг", "Срок", "Статус", "Решение")
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        heading = match.group(1)
        body = text[match.end():end]
        for field in required:
            if not re.search(rf"(?m)^{re.escape(field)}:\s*\S+", body):
                errors.append(f"{heading}: нет поля {field}")
        status = re.search(r"(?m)^Статус:\s*(.+)$", body)
        criticality = re.search(r"(?m)^Критичность:\s*(.+)$", body)
        opened = re.search(r"(?m)^Дата открытия:\s*(.+)$", body)
        if status and "открыт" in status.group(1) and criticality and criticality.group(1).lower() in {"production", "критические данные"}:
            if opened and opened.group(1) < "2000-01-01":
                errors.append(f"{heading}: критическая дыра просрочена")
    return errors


def check_impact(workspace, repo=None, base=None):
    workspace = Path(workspace)
    impact = load_json(workspace / "impact.json")
    if impact is None:
        return ["Нет impact.json с ответами на восемь вопросов"]
    answers = impact.get("answers", [])
    errors = []
    by_id = {answer.get("question"): answer for answer in answers}
    for question in QUESTION_IDS:
        answer = by_id.get(question)
        if not answer or answer.get("answer") not in {"yes", "no"} or not answer.get("evidence"):
            errors.append(f"Вопрос {question}: нет ответа yes/no и доказательства")
    if repo and base:
        changed = subprocess.run(["git", "-C", str(repo), "diff", "--name-only", f"{base}...HEAD"], capture_output=True, text=True, check=True).stdout.splitlines()
        allowed = set(impact.get("files", []))
        for path in changed:
            if path not in allowed:
                errors.append(f"Файл не назван в карте влияния: {path}")
    return errors


def check_environment_init(workspace, repo=None):
    workspace = Path(workspace)
    mode = load_json(workspace / "mode.json")
    if mode is None:
        return ["Нет mode.json с режимом и цитатой согласия"]
    errors = []
    if not mode.get("mode_quote") or not mode.get("storage_quote"):
        errors.append("Режим и согласие хранения должны быть записаны цитатами человека")
    if not mode.get("approved_by") or not mode.get("approved_at"):
        errors.append("У согласия нет автора или даты")
    environment = load_json(workspace / "environment.json")
    if environment is None:
        errors.append("Нет environment.json с проверенными командами")
        return errors
    commands = environment.get("commands", [])
    if not commands:
        errors.append("Нет команд setup/test/cleanup")
    if environment.get("cleanup") and not environment.get("guard_command"):
        errors.append("Для cleanup нет сторожа тестовой среды")
    if repo:
        if environment.get("guard_command"):
            guard = subprocess.run(environment["guard_command"], cwd=repo, shell=True, capture_output=True, text=True)
            if guard.returncode != 0:
                errors.append("Сторож тестовой среды не подтвердил среду")
        for item in commands:
            result = subprocess.run(item.get("command", ""), cwd=repo, shell=True, capture_output=True, text=True)
            expected = item.get("expected_exit", 0)
            if result.returncode != expected:
                errors.append(f"Команда {item.get('name')} завершилась кодом {result.returncode}")
    return errors


def check_storage_init(workspace, repo=None):
    storage = load_json(workspace / "storage.json")
    if storage is None:
        return ["Нет storage.json"]
    if not storage.get("remote"):
        return ["Не указан закрытый remote записей"]
    if not repo:
        return []
    with tempfile.TemporaryDirectory() as tmp:
        result = subprocess.run(["git", "clone", "--no-checkout", storage["remote"], tmp], capture_output=True, text=True)
        if result.returncode != 0:
            return ["Пробный clone хранилища записей не прошёл"]
    return []


def check_worktree(workspace, repo=None, base=None):
    if not repo or not base:
        return ["Для package нужны repo и base для проверки обхода"]
    workspace = Path(workspace)
    orchestration = load_json(workspace / "orchestration.json")
    if orchestration is None:
        return ["Нет orchestration.json с записями переходов"]
    commits = subprocess.run(["git", "-C", str(repo), "rev-list", "--ancestry-path", f"{base}..HEAD"], capture_output=True, text=True, check=True).stdout.splitlines()
    recorded = set(orchestration.get("commits", []))
    errors = [f"Коммит мимо оркестратора: {sha}" for sha in commits if sha not in recorded]
    impact = load_json(workspace / "impact.json", {})
    allowed = set(impact.get("files", []))
    status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True, check=True).stdout.splitlines()
    for line in status:
        path = line[3:]
        if path not in allowed:
            errors.append(f"Неучтённое изменение рабочей копии: {path}")
    return errors


def write_junit(workspace, result):
    suite = ET.Element("testsuite", name=f"method-{result['task']}-{result['stage']}", tests=str(len(result["checks"])))
    for check in result["checks"]:
        case = ET.SubElement(suite, "testcase", name=check["name"])
        if check.get("skipped"):
            ET.SubElement(case, "skipped")
        for error in check["errors"]:
            failure = ET.SubElement(case, "failure", message=error)
            failure.text = error
    runs = Path(workspace) / "runs"
    runs.mkdir(exist_ok=True)
    ET.ElementTree(suite).write(runs / f"{result['stage']}.xml", encoding="utf-8", xml_declaration=True)


def run_checks(workspace, stage="package", repo=None, base=None, history=False, skip=None, attempt=1, approved_by=None, approved_at=None, skip_reason=None):
    if attempt not in {1, 2, 3}:
        raise ValueError("attempt должен быть 1, 2 или 3")
    workspace = Path(workspace)
    checks = {}
    if stage in {"after-a", "package"}:
        checks["request"] = check_request(workspace, stage)
        checks["work_mode"] = check_work_mode(workspace)
        checks["impact"] = check_impact(workspace, repo if stage == "after-e" else None, base if stage == "after-e" else None)
    if stage in {"after-e", "package"}:
        checks["tests"] = check_tests(workspace)
    if stage != "init":
        checks["steps"] = check_steps(workspace, stage)
    checks["sensitive"] = check_sensitive(workspace, repo, base, history)
    if stage in {"after-e", "package", "init"}:
        checks["invisible"] = check_invisible(workspace, repo, base)
    if stage in {"after-a", "package", "init"}:
        checks["agents"] = check_agents(workspace, repo)
    if stage in {"after-a", "package", "init"}:
        checks["conflicts"] = check_conflicts(workspace)
    if stage == "after-e":
        checks["impact"] = check_impact(workspace, repo, base)
    if stage == "package":
        checks["worktree"] = check_worktree(workspace, repo, base)
    if stage == "init":
        checks["environment_init"] = check_environment_init(workspace, repo)
        checks["storage_init"] = check_storage_init(workspace, repo)
    allowed_skips = set(checks)
    unknown_skips = set(skip or []) - allowed_skips
    if unknown_skips:
        raise ValueError(f"Неизвестные проверки для пропуска: {sorted(unknown_skips)}")
    if skip and (not approved_by or not approved_at or not skip_reason):
        raise ValueError("Пропуск требует approved_by, approved_at и skip_reason")
    result_checks = []
    for name, errors in checks.items():
        skipped = name in set(skip or [])
        result_checks.append({"name": name, "passed": skipped or not errors, "skipped": skipped, "errors": [] if skipped else errors})
    result = {
        "task": workspace.name,
        "stage": stage,
        "attempt": attempt,
        "passed": all(check["passed"] for check in result_checks),
        "checks": result_checks,
        "instruments": {"sensitive": "gitleaks" if shutil.which("gitleaks") else "patterns"},
    }
    if skip:
        result["approval"] = {"approved_by": approved_by, "approved_at": approved_at, "reason": skip_reason}
    output = workspace / "checks.json"
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_junit(workspace, result)
    return result
