import subprocess
import tempfile
import unittest
from pathlib import Path

from test_runner import run_tests


class TestRunnerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp.name) / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.email", "dev@example.test"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.name", "Developer"], cwd=self.repo, check=True)
        (self.repo / "value.txt").write_text("1\n", encoding="utf-8")
        subprocess.run(["git", "add", "value.txt"], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-qm", "Initial"], cwd=self.repo, check=True)
        self.base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.repo, text=True).strip()
        self.tests = Path(self.temp.name) / "tests"
        self.tests.mkdir()
        (self.tests / "test_value.py").write_text(
            "from pathlib import Path\nvalue = Path('value.txt').read_text().strip()\nassert value == '2', f'ожидалось 2, получено {value}'\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_red_baseline_without_source_access(self):
        evidence = run_tests(self.repo, self.base, self.tests, "python3 acceptance_tests/test_value.py")
        run = evidence["red"][0]
        self.assertEqual(1, run["exit_code"])
        self.assertEqual("orchestrator", run["recorded_by"])
        self.assertNotIn(str(self.repo), run["output"])

    def test_green_after_change(self):
        (self.repo / "value.txt").write_text("2\n", encoding="utf-8")
        subprocess.run(["git", "add", "value.txt"], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-qm", "Change value"], cwd=self.repo, check=True)
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.repo, text=True).strip()
        evidence = run_tests(self.repo, head, self.tests, "python3 acceptance_tests/test_value.py")
        self.assertEqual(0, evidence["red"][0]["exit_code"])


if __name__ == "__main__":
    unittest.main()
