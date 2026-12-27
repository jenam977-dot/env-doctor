import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from env_doctor.cli import main
from env_doctor.core import (diagnose, diagnose_advanced, drift_score,
                             parse_env_file, scan_code_usage,
                             shannon_entropy_bits, write_example)
from env_doctor.render import render_html, render_json, render_markdown, render_table

SECRET = "sk-live-THIS-MUST-NEVER-PRINT-1234567890"


def make(root, env=None, example=None, workflow=None, code=None, gitignore=None):
    root = Path(root)
    if env is not None:
        (root / ".env").write_text(env)
    if example is not None:
        (root / ".env.example").write_text(example)
    if workflow is not None:
        wf = root / ".github" / "workflows"
        wf.mkdir(parents=True)
        (wf / "ci.yml").write_text(workflow)
    if code is not None:
        (root / "app.py").write_text(code)
    if gitignore is not None:
        (root / ".gitignore").write_text(gitignore)
    return root


def rules(findings):
    return {f.rule for f in findings}


class TestParse(unittest.TestCase):
    def test_parse_export_quotes_comments_duplicates(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / ".env"
            p.write_text(f"# c\nexport A=1\nB='two words'\nA=2\nBAD LINE\nEMPTY=\n")
            parsed = parse_env_file(p)
            self.assertEqual(set(parsed.entries), {"A", "B", "EMPTY"})
            self.assertEqual(parsed.duplicates, [("A", 4)])
            self.assertEqual(parsed.invalid_lines, [5])
            self.assertTrue(parsed.entries["EMPTY"].empty)

    def test_entropy(self):
        self.assertEqual(shannon_entropy_bits(""), 0.0)
        self.assertLess(shannon_entropy_bits("password123"), 50)
        self.assertGreater(shannon_entropy_bits("xK9$mQ2!vR8#pL4&zN7@wT3%yH6^"), 50)


class TestDiagnose(unittest.TestCase):
    def test_missing_extra_empty_placeholder(self):
        with tempfile.TemporaryDirectory() as d:
            root = make(d, env="A=1\nEXTRA=2\nEMPTY=\nAPI_KEY=changeme\n",
                        example="A=\nMISSING=\nEMPTY=\nAPI_KEY=changeme\n")
            found = rules(diagnose(root))
            self.assertTrue({"ED008", "ED009", "ED010", "ED011"} <= found)

    def test_secret_in_example_critical_and_never_printed(self):
        with tempfile.TemporaryDirectory() as d:
            root = make(d, env=f"API_KEY={SECRET}\n", example=f"API_KEY={SECRET}\n")
            findings, usage = diagnose_advanced(root)
            self.assertIn("ED006", rules(findings))
            for out in (render_table(findings, usage), render_json(findings, usage),
                        render_markdown(findings, usage), render_html(findings, usage)):
                self.assertNotIn(SECRET, out)
                self.assertNotIn("THIS-MUST-NEVER-PRINT", out)

    def test_workflow_secret_ref_and_literal(self):
        wf = ("name: CI\non: [push]\njobs:\n  t:\n    runs-on: ubuntu-latest\n"
              "    env:\n      API_KEY: " + SECRET + "\n"
              "    steps:\n      - run: echo ${{ secrets.DEPLOY_TOKEN }}\n")
        with tempfile.TemporaryDirectory() as d:
            root = make(d, env="A=1\n", example="A=\n", workflow=wf)
            found = rules(diagnose(root))
            self.assertIn("ED014", found)   # undocumented secret ref
            self.assertIn("ED016", found)   # literal secret in workflow

    def test_unignored_env_in_git_repo(self):
        with tempfile.TemporaryDirectory() as d:
            root = make(d, env="A=1\n", example="A=\n", gitignore="node_modules\n")
            (root / ".git").mkdir()
            self.assertIn("ED002", rules(diagnose(root)))

    def test_missing_files_error(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(FileNotFoundError):
                diagnose(Path(d))
            self.assertEqual(main([d]), 2)


class TestAdvanced(unittest.TestCase):
    def test_code_usage_graph(self):
        with tempfile.TemporaryDirectory() as d:
            root = make(d, env="A=1\n", example="A=\nUNUSED=\n",
                        code='import os\nx=os.environ["A"]\ny=os.getenv("UNDOCUMENTED")\n')
            usage = scan_code_usage(root)
            self.assertEqual(set(usage), {"A", "UNDOCUMENTED"})
            findings, _ = diagnose_advanced(root)
            self.assertIn("ED018", rules(findings))  # code reads undocumented
            self.assertIn("ED020", rules(findings))  # documented, unused

    def test_weak_secret_entropy(self):
        with tempfile.TemporaryDirectory() as d:
            root = make(d, env="API_KEY=password123\n", example="API_KEY=changeme\n")
            findings, _ = diagnose_advanced(root)
            weak = [f for f in findings if f.rule == "ED021"]
            self.assertTrue(weak)
            self.assertNotIn("password123", weak[0].message)

    def test_drift_score(self):
        with tempfile.TemporaryDirectory() as d:
            root = make(d, env="A=1\n", example="A=\n")
            findings, _ = diagnose_advanced(root)
            score, grade = drift_score(findings)
            self.assertEqual((score, grade), (100, "healthy"))

    def test_write_example_never_copies_values(self):
        with tempfile.TemporaryDirectory() as d:
            root = make(d, env=f"API_KEY={SECRET}\n", example="A=\n",
                        code='import os\nx=os.getenv("REGION")\n')
            added = write_example(root)
            self.assertEqual(added, ["API_KEY", "REGION"])
            text = (root / ".env.example").read_text()
            self.assertIn("API_KEY=\n", text)
            self.assertNotIn(SECRET, text)

    def test_cli_exit_codes_and_json(self):
        with tempfile.TemporaryDirectory() as d:
            root = make(d, env="A=1\n", example="A=\nMISSING=\n")
            self.assertEqual(main([str(root)]), 1)          # high finding
            self.assertEqual(main([str(root), "--fail-on", "critical"]), 0)
        with tempfile.TemporaryDirectory() as d:
            root = make(d, env="A=1\n", example="A=\n")
            out = Path(d) / "report.json"
            self.assertEqual(main([str(root), "--format", "json",
                                   "--output", str(out), "--graph"]), 0)
            data = json.loads(out.read_text())
            self.assertEqual(data["drift_score"], 100)


if __name__ == "__main__":
    unittest.main()
