import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from check_test_tree import write_snapshot
from checks_core import check_invisible, check_request, check_sensitive, check_tests, run_checks


class ChecksTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temp.name) / "ORD-1"
        self.workspace.mkdir()
        (self.workspace / "request.txt").write_text("Добавь поле комментария. Напиши тесты.", encoding="utf-8")
        (self.workspace / "requirements.json").write_text(json.dumps([
            {"id": "T-1", "source": "Добавь поле комментария", "result": "Поле и миграция готовы"},
            {"id": "T-2", "source": "Напиши тесты", "result": "Тесты добавлены"},
        ], ensure_ascii=False), encoding="utf-8")
        (self.workspace / "package.md").write_text("T-1: поле готово. T-2: тесты зелёные.", encoding="utf-8")
        (self.workspace / "tests").mkdir()
        (self.workspace / "tests" / "test_comment.py").write_text("assert True\n", encoding="utf-8")
        write_snapshot(self.workspace / "tests", self.workspace / "test-manifest.json")

    def tearDown(self):
        self.temp.cleanup()

    def test_request_passes(self):
        self.assertEqual([], check_request(self.workspace))

    def test_request_finds_unmapped_sentence(self):
        (self.workspace / "requirements.json").write_text(json.dumps([
            {"id": "T-1", "source": "Добавь поле комментария", "result": "Готово"}
        ], ensure_ascii=False), encoding="utf-8")
        errors = check_request(self.workspace)
        self.assertTrue(any("Запрос без Т-N" in error for error in errors))

    def test_red_and_manifest_pass(self):
        (self.workspace / "evidence.json").write_text(json.dumps({
            "change_type": "new",
            "red": [{"command": "pytest", "exit_code": 1, "output": "missing field"}]
        }), encoding="utf-8")
        self.assertEqual([], check_tests(self.workspace))

    def test_missing_red_fails(self):
        (self.workspace / "evidence.json").write_text(json.dumps({"change_type": "new", "red": []}), encoding="utf-8")
        self.assertIn("Нет красного результата на старом поведении", check_tests(self.workspace))

    def test_changed_test_tree_fails(self):
        (self.workspace / "evidence.json").write_text(json.dumps({
            "change_type": "new",
            "red": [{"command": "pytest", "exit_code": 1, "output": "missing field"}]
        }), encoding="utf-8")
        (self.workspace / "tests" / "test_comment.py").write_text("assert False\n", encoding="utf-8")
        self.assertTrue(any("Дерево тестов изменилось" in error for error in check_tests(self.workspace)))

    def test_sensitive_does_not_print_values(self):
        secret = "private@example.com"
        (self.workspace / "notes.md").write_text(f"contact={secret}; token=abc123", encoding="utf-8")
        findings = check_sensitive(self.workspace)
        self.assertTrue(findings)
        self.assertNotIn(secret, " ".join(findings))

    def make_repo(self, message):
        repo = Path(self.temp.name) / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "dev@example.test"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "Developer"], cwd=repo, check=True)
        (repo / "main.py").write_text("print('ok')\n", encoding="utf-8")
        subprocess.run(["git", "add", "main.py"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-qm", "Initial"], cwd=repo, check=True)
        base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
        (repo / "main.py").write_text("print('changed')\n", encoding="utf-8")
        subprocess.run(["git", "add", "main.py"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-qm", message], cwd=repo, check=True)
        return repo, base

    def test_invisible_clean(self):
        repo, base = self.make_repo("Update order logic")
        self.assertEqual([], check_invisible(self.workspace, repo, base))

    def test_invisible_finds_agent(self):
        repo, base = self.make_repo("Агент помог с заказом")
        self.assertTrue(check_invisible(self.workspace, repo, base))

    def test_run_writes_machine_result(self):
        (self.workspace / "evidence.json").write_text(json.dumps({
            "change_type": "new",
            "red": [{"command": "pytest", "exit_code": 1, "output": "missing field"}]
        }), encoding="utf-8")
        result = run_checks(self.workspace)
        self.assertTrue(result["passed"])
        self.assertTrue((self.workspace / "checks.json").is_file())


if __name__ == "__main__":
    unittest.main()
