import json
import re
import subprocess
import unicodedata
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
SNILS = re.compile(r"(?<!\d)\d{3}[\s-]?\d{3}[\s-]?\d{3}[\s-]?\d{3}(?!\d)")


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


def check_request(workspace):
    workspace = Path(workspace)
    errors = []
    request_path = workspace / "request.txt"
    requirements_path = workspace / "requirements.json"
    package_path = workspace / "package.md"
    if not request_path.is_file() or not requirements_path.is_file():
        return ["Нет request.txt или requirements.json"]
    if not package_path.is_file():
        return ["Нет package.md с итогами требований"]

    request = request_path.read_text(encoding="utf-8")
    requirements = json.loads(requirements_path.read_text(encoding="utf-8"))
    if not isinstance(requirements, list) or not requirements:
        return ["requirements.json должен содержать непустой список"]
    package = normalize(package_path.read_text(encoding="utf-8"))
    remaining = list(split_request(request))
    for requirement in requirements:
        source = requirement.get("source", "").strip()
        result = requirement.get("result", "").strip()
        if not source or not result:
            errors.append(f"{requirement.get('id', '<без ID>')}: нет источника или итога")
            continue
        if requirement.get("id", "") not in package_path.read_text(encoding="utf-8"):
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
    for sentence in remaining:
        errors.append(f"Запрос без Т-N: {sentence}")
    return errors


def check_tests(workspace):
    workspace = Path(workspace)
    evidence_path = workspace / "evidence.json"
    if not evidence_path.is_file():
        return ["Нет evidence.json с доказательствами проверок"]
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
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


def sensitive_matches(text, path="<text>"):
    findings = []
    for line_number, line in enumerate(text.splitlines(), 1):
        for match in SECRET_ASSIGNMENT.finditer(line):
            if match.group(2).lower() not in {"<...>", "...", "example", "placeholder", "null"}:
                findings.append(f"{path}:{line_number}:секрет")
        if EMAIL.search(line):
            findings.append(f"{path}:{line_number}:email")
        if PEM.search(line):
            findings.append(f"{path}:{line_number}:ключ")
        if PHONE.search(line):
            findings.append(f"{path}:{line_number}:телефон")
        for match in CARD.finditer(line):
            value = match.group(0)
            if luhn(value):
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
            log = subprocess.run(["git", "-C", str(repo), "log", "-p", "--all"], capture_output=True, text=True, check=True).stdout
            findings.extend(sensitive_matches(log, "history"))
    return findings


def check_invisible(workspace, repo=None, base=None):
    if not repo or not base:
        return []
    workspace = Path(workspace)
    errors = []
    branch = subprocess.run(["git", "-C", str(repo), "branch", "--show-current"], capture_output=True, text=True, check=True).stdout.strip()
    if AGENT_TERMS.search(branch):
        errors.append("Ветка содержит признак агента")
    commits = subprocess.run(["git", "-C", str(repo), "log", "--format=%B", f"{base}..HEAD"], capture_output=True, text=True, check=True).stdout
    if AGENT_TERMS.search(commits):
        errors.append("Коммит содержит признак агента")
    changed = subprocess.run(["git", "-C", str(repo), "diff", "--name-only", f"{base}...HEAD"], capture_output=True, text=True, check=True).stdout.splitlines()
    mode = "closed"
    mode_path = workspace / "mode.json"
    if mode_path.is_file():
        mode = json.loads(mode_path.read_text(encoding="utf-8")).get("mode", mode)
    if mode == "closed":
        forbidden = [path for path in changed if path == "AGENTS.md" or path in {"CLAUDE.md", "GEMINI.md"} or path.startswith(("method/", "projects/"))]
        if forbidden:
            errors.append(f"Файлы методики в проекте: {forbidden}")
    diff = subprocess.run(["git", "-C", str(repo), "diff", "--unified=0", f"{base}...HEAD"], capture_output=True, text=True, check=True).stdout
    added = "\n".join(line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))
    if AGENT_TERMS.search(added):
        errors.append("Diff содержит признак агента")
    mr_path = workspace / "mr.json"
    if mr_path.is_file() and AGENT_TERMS.search(mr_path.read_text(encoding="utf-8")):
        errors.append("Описание MR содержит признак агента")
    return errors


def run_checks(workspace, stage="package", repo=None, base=None, history=False):
    workspace = Path(workspace)
    checks = {}
    if stage in {"after-a", "package"}:
        checks["request"] = check_request(workspace)
    if stage in {"after-e", "package"}:
        checks["tests"] = check_tests(workspace)
    checks["sensitive"] = check_sensitive(workspace, repo, base, history)
    if stage in {"after-e", "package", "init"}:
        checks["invisible"] = check_invisible(workspace, repo, base)
    result = {
        "task": workspace.name,
        "stage": stage,
        "passed": not any(checks.values()),
        "checks": [{"name": name, "passed": not errors, "errors": errors} for name, errors in checks.items()],
    }
    output = workspace / "checks.json"
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result
