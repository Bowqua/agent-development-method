import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from check_test_tree import write_snapshot
from orchestrator import next_stage, record_step, scaffold, summary


class OrchestratorTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.workspace = scaffold(Path(self.temp.name) / "ORD-1")
        (self.workspace / "request.txt").write_text("Добавь поле. Напиши тесты.", encoding="utf-8")
        (self.workspace / "requirements.json").write_text(json.dumps([
            {"id": "T-1", "source": "Добавь поле", "criterion": "Поле сохраняется", "result": "Поле добавлено"},
            {"id": "T-2", "source": "Напиши тесты", "criterion": "Тесты покрывают поле", "result": "Тесты добавлены"},
        ], ensure_ascii=False), encoding="utf-8")
        (self.workspace / "package.md").write_text("T-1: поле добавлено. T-2: тесты добавлены.", encoding="utf-8")
        (self.workspace / "evidence.json").write_text(json.dumps({
            "change_type": "new",
            "red": [{"command": "pytest", "exit_code": 1, "output": "missing", "recorded_by": "orchestrator"}],
        }), encoding="utf-8")
        (self.workspace / "mode.json").write_text(json.dumps({"mode": "closed", "work_mode": "пачкой", "mode_quote": "закрытый режим", "storage_quote": "можно хранить записи", "approved_by": "owner", "approved_at": "2026-12-16"}, ensure_ascii=False), encoding="utf-8")
        (self.workspace / "environment.json").write_text(json.dumps({"commands": [{"name": "test", "command": "true", "expected_exit": 0}]}), encoding="utf-8")
        (self.workspace / "storage.json").write_text(json.dumps({"remote": str(Path(self.temp.name) / "repo")}), encoding="utf-8")
        (self.workspace / "impact.json").write_text(json.dumps({
            "answers": [{"question": str(index), "answer": "no", "evidence": "baseline.md"} for index in range(1, 9)],
            "files": ["main.py"],
        }), encoding="utf-8")
        (self.workspace / "conflicts.md").write_text(
            "# Дыры\n\n## К-1. Тестовая дыра\nТип: дыра\nКритичность: обычная\nДата открытия: 2026-01-01\nВладелец: тест\nСледующий шаг: решено\nСрок: 2026-12-31\nСтатус: разрешён\nРешение: подтверждено\n",
            encoding="utf-8",
        )
        (self.workspace / "tests" / "test_field.py").write_text("assert True\n", encoding="utf-8")
        write_snapshot(self.workspace / "tests", self.workspace / "test-manifest.json")
        self.repo = Path(self.temp.name) / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.email", "dev@example.test"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.name", "Developer"], cwd=self.repo, check=True)
        (self.repo / "main.py").write_text("print('initial')\n", encoding="utf-8")
        subprocess.run(["git", "add", "main.py"], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-qm", "Initial"], cwd=self.repo, check=True)
        self.base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.repo, text=True).strip()
        (self.repo / "main.py").write_text("print('changed')\n", encoding="utf-8")
        subprocess.run(["git", "add", "main.py"], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-qm", "Update field"], cwd=self.repo, check=True)

    def tearDown(self):
        self.temp.cleanup()

    def test_chronological_path(self):
        for stage in ("init", "after-a", "after-e"):
            result = next_stage(self.workspace, stage, self.repo, self.base)
            self.assertTrue(result["passed"], result)
        review = self.workspace / "review.md"
        review.write_text("Независимая проверка", encoding="utf-8")
        record_step(self.workspace, "J", review, self.repo, self.base)
        result = next_stage(self.workspace, "package", self.repo, self.base)
        steps = json.loads((self.workspace / "steps.json").read_text(encoding="utf-8"))
        self.assertTrue(all(step["status"] == "done" for step in steps))
        orchestration = json.loads((self.workspace / "orchestration.json").read_text(encoding="utf-8"))
        self.assertEqual(1, len(orchestration["commits"]))

    def test_unrecorded_commit_is_blocked(self):
        repo = self.repo
        (repo / "other.py").write_text("print('bypass')\n", encoding="utf-8")
        subprocess.run(["git", "add", "other.py"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-qm", "Bypass"], cwd=repo, check=True)
        for stage in ("init", "after-a", "after-e"):
            next_stage(self.workspace, stage, repo, self.base)
        review = self.workspace / "review.md"
        review.write_text("Независимая проверка", encoding="utf-8")
        record_step(self.workspace, "J", review, repo, self.base)
        result = next_stage(self.workspace, "package", repo, self.base)
        self.assertFalse(result["passed"])
        self.assertTrue(any("мимо оркестратора" in error for check in result["checks"] for error in check["errors"]))

    def test_summary_by_owner(self):
        self.assertIn("тест:", summary(self.workspace))


if __name__ == "__main__":
    unittest.main()
