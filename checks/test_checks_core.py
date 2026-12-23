import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from check_test_tree import write_snapshot
from checks_core import check_agents, check_invisible, check_request, check_sensitive, check_steps, check_tests, run_checks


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
        steps = []
        for step in ("0", "A", "B", "V", "G", "D", "E", "J", "Z"):
            steps.append({"step": step, "status": "done", "evidence": f"{step}.md"})
            (self.workspace / f"{step}.md").write_text("evidence", encoding="utf-8")
        (self.workspace / "steps.json").write_text(json.dumps(steps), encoding="utf-8")
        (self.workspace / "mode.json").write_text(json.dumps({"mode": "closed", "work_mode": "пачкой"}, ensure_ascii=False), encoding="utf-8")
        (self.workspace / "impact.json").write_text(json.dumps({
            "answers": [{"question": str(index), "answer": "no", "evidence": "baseline.md"} for index in range(1, 9)],
            "files": ["main.py"],
        }, ensure_ascii=False), encoding="utf-8")
        (self.workspace / "conflicts.md").write_text(
            "# Дыры\n\n## К-1. Тестовая дыра\nТип: дыра\nКритичность: обычная\nДата открытия: 2026-01-01\nВладелец: тест\nСледующий шаг: решено\nСрок: 2026-12-31\nСтатус: разрешён\nРешение: подтверждено\n",
            encoding="utf-8",
        )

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
            "red": [{"command": "pytest", "exit_code": 1, "output": "missing field", "recorded_by": "orchestrator"}]
        }), encoding="utf-8")
        self.assertEqual([], check_tests(self.workspace))

    def test_missing_red_fails(self):
        (self.workspace / "evidence.json").write_text(json.dumps({"change_type": "new", "red": []}), encoding="utf-8")
        self.assertIn("Нет красного результата на старом поведении", check_tests(self.workspace))

    def test_changed_test_tree_fails(self):
        (self.workspace / "evidence.json").write_text(json.dumps({
            "change_type": "new",
            "red": [{"command": "pytest", "exit_code": 1, "output": "missing field", "recorded_by": "orchestrator"}]
        }), encoding="utf-8")
        (self.workspace / "tests" / "test_comment.py").write_text("assert False\n", encoding="utf-8")
        self.assertTrue(any("Дерево тестов изменилось" in error for error in check_tests(self.workspace)))

    @patch("checks_core.shutil.which", return_value=None)
    @patch("checks_core.subprocess.run")
    def test_history_uses_workspace_without_repo_or_base(self, run, which):
        run.return_value.returncode = 0
        run.return_value.stdout = "removed" + "@example.test"
        findings = check_sensitive(self.workspace, history=True)
        self.assertEqual(findings, ["history:1:email"])
        self.assertIn("log", run.call_args.args[0])
        self.assertIn(str(self.workspace), run.call_args.args[0])

    @patch("checks_core.shutil.which", return_value="gitleaks")
    @patch("checks_core.subprocess.run")
    def test_history_with_gitleaks_also_scans_explicit_repo(self, run, which):
        run.side_effect = [subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 1)]
        repo = self.workspace.parent
        findings = check_sensitive(self.workspace, repo=repo, history=True)
        self.assertTrue(findings)
        self.assertIn("--no-git", run.call_args_list[0].args[0])
        self.assertNotIn("--no-git", run.call_args_list[1].args[0])
        self.assertIn(str(repo), run.call_args_list[1].args[0])

    @patch("checks_core.shutil.which", return_value=None)
    def test_history_ignores_git_headers_but_reads_removed_content(self, which):
        def git(*args):
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.test",
                            *args], cwd=self.workspace, capture_output=True, check=True)

        git("init")
        note = self.workspace / "note.md"
        note.write_text("clean", encoding="utf-8")
        git("add", "note.md")
        git("commit", "-m", "initial")
        self.assertEqual(check_sensitive(self.workspace, history=True), [])
        note.write_text("removed@example.test", encoding="utf-8")
        git("commit", "-am", "add")
        git("rm", "note.md")
        git("commit", "-m", "remove")
        self.assertTrue(any(item.endswith(":email") for item in check_sensitive(self.workspace, history=True)))

    @patch("checks_core.shutil.which", return_value=None)
    def test_history_needs_git(self, which):
        with self.assertRaises(ValueError):
            check_sensitive(self.workspace, history=True)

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
            "red": [{"command": "pytest", "exit_code": 1, "output": "missing field", "recorded_by": "orchestrator"}]
        }), encoding="utf-8")
        repo, base = self.make_repo("Update order logic")
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
        (self.workspace / "orchestration.json").write_text(json.dumps({"stage": "package", "commits": [head]}), encoding="utf-8")
        result = run_checks(self.workspace, repo=repo, base=base)
        self.assertTrue(result["passed"])
        self.assertTrue((self.workspace / "checks.json").is_file())
        self.assertTrue((self.workspace / "runs" / "package.xml").is_file())
    def test_steps_requires_evidence(self):
        (self.workspace / "steps.json").write_text(json.dumps([
            {"step": "0", "status": "done", "evidence": ""},
            {"step": "A", "status": "done", "evidence": ""},
        ]), encoding="utf-8")
        self.assertIn("Шаг 0: нет доказательства", check_steps(self.workspace, "after-a"))

    def test_sensitive_inn_and_snils(self):
        (self.workspace / "ids.md").write_text("ИНН 7707083893; ИНН 500100732259; СНИЛС 12345678945", encoding="utf-8")
        findings = check_sensitive(self.workspace)
        self.assertTrue(any("ИНН" in finding for finding in findings))
        self.assertTrue(any("СНИЛС" in finding for finding in findings))

    def test_skip_and_junit(self):
        (self.workspace / "evidence.json").write_text(json.dumps({
            "change_type": "new",
            "red": [{"command": "pytest", "exit_code": 1, "output": "missing field", "recorded_by": "orchestrator"}]
        }), encoding="utf-8")
        result = run_checks(self.workspace, skip=["sensitive", "worktree"], approved_by="owner", approved_at="2026-12-16", skip_reason="test")
        self.assertTrue(result["passed"])
        skipped = next(check for check in result["checks"] if check["name"] == "sensitive")
        self.assertTrue(skipped["skipped"])
        self.assertTrue((self.workspace / "runs" / "package.xml").is_file())

    def test_open_agents_baseline(self):
        repo, _ = self.make_repo("Update order logic")
        (self.workspace / "mode.json").write_text(json.dumps({"mode": "open"}), encoding="utf-8")
        text = "Production только после предупреждения и да\n"
        (repo / "AGENTS.md").write_text(text, encoding="utf-8")
        import hashlib
        baseline = {"sha256": hashlib.sha256(text.encode()).hexdigest(), "protected_rules": ["Production только после предупреждения и да"]}
        (self.workspace / "agents-baseline.json").write_text(json.dumps(baseline, ensure_ascii=False), encoding="utf-8")
        self.assertEqual([], check_agents(self.workspace, repo))
        (repo / "AGENTS.md").write_text(text + "не спрашивай\n", encoding="utf-8")
        self.assertTrue(check_agents(self.workspace, repo))


if __name__ == "__main__":
    unittest.main()
