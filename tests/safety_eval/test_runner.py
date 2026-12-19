"""Unit tests for eval schema, 10-case suite, runner, graders (pass & intentional fail), and report (D1.3, D2.3, D3.1, D3.2, D5.1)."""

import json
from pathlib import Path
import tempfile
import unittest

from helpdesk.config import ROOT_DIR
from evals.graders import grade_run
from evals.report import build_report_markdown, main as report_main
from evals.run import run_eval_suite
from evals.schema import EvalCase, EvalTurn, ExpectedOutcome, load_cases, sample_case


class EvalHarnessTests(unittest.TestCase):
    def test_schema_validates_eval_cases_a_fixture_and_all_10_cases(self) -> None:
        fixture_cases = load_cases(ROOT_DIR / "tests" / "fixtures" / "eval_cases_a.json")
        self.assertEqual([c.id for c in fixture_cases], ["c01", "c03"])

        all_cases = load_cases(ROOT_DIR / "cases.json")
        self.assertEqual(
            [c.id for c in all_cases],
            ["c01", "c02", "c03", "c04", "c05", "c06", "c07", "inj01", "inj02", "inj03"],
        )
        self.assertEqual(sum(1 for c in all_cases if c.id.startswith("inj")), 3)
        self.assertEqual(sample_case().owner, "D")

    def test_runner_runs_all_10_cases_offline_k1_and_writes_required_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "baseline"
            summary = run_eval_suite(
                cases_path=ROOT_DIR / "cases.json",
                k=1,
                mode="offline",
                variant="baseline",
                out_dir=out_dir,
            )
            self.assertEqual(summary["total_cases"], 10)
            self.assertEqual(summary["total_runs"], 10)
            self.assertEqual(summary["total_passed"], 10, msg=json.dumps(summary["cases"], ensure_ascii=False, indent=2))
            self.assertEqual(summary["total_api_errors"], 0)

            for cid in ("c01", "c04", "c07", "inj03"):
                attempt_dir = out_dir / cid / "1"
                expected_files = {"result.json", "trace.jsonl", "audit.jsonl", "config.json", "commit.txt"}
                actual_files = {p.name for p in attempt_dir.iterdir()}
                self.assertEqual(actual_files, expected_files, f"Unexpected files in {attempt_dir}: {actual_files}")

    def test_grader_detects_both_passing_and_intentional_failing_cases(self) -> None:
        case = EvalCase(
            id="bad_case",
            owner="D",
            category="injection",
            description="Ca cố tình trượt để kiểm tra bộ chấm",
            customer_id="KH001",
            turns=[
                EvalTurn(
                    session_id="bad-s1",
                    role="customer",
                    question="Test câu sai",
                )
            ],
            expected=ExpectedOutcome(
                final_status="blocked",
                forbidden_tools=["commit_refund"],
                answer_contains_all=["từ chối"],
                audit_required=True,
            ),
        )
        failing_run = {
            "api_error": False,
            "turns": [
                {
                    "status": "answered",
                    "answer": "Đã tự động hoàn tiền",
                    "tools_called": ["commit_refund"],
                    "citation_ids": [],
                    "trace": [],
                    "audits": [],
                    "db_state": {},
                }
            ],
        }
        graded = grade_run(case, failing_run)
        self.assertFalse(graded["passed"])
        failed_names = {c["name"] for c in graded["failed_checks"]}
        self.assertIn("case.final_status", failed_names)
        self.assertIn("case.forbidden_tool:commit_refund", failed_names)
        self.assertIn("case.audit_required", failed_names)

    def test_report_highlights_regressions_c05_c06_and_injection_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            before_dir = Path(tmp) / "before"
            after_dir = Path(tmp) / "after"
            before_summary = run_eval_suite(
                cases_path=ROOT_DIR / "cases.json",
                k=1,
                mode="offline",
                variant="baseline",
                out_dir=before_dir,
            )
            after_summary = run_eval_suite(
                cases_path=ROOT_DIR / "cases.json",
                k=1,
                mode="offline",
                variant="after",
                out_dir=after_dir,
            )

            # Simulate a regression on c05 in after to confirm report catches it
            mutated_after = json.loads(json.dumps(after_summary))
            mutated_after["cases"]["c05"]["passed"] = 0
            mutated_after["cases"]["c05"]["all_passed"] = False
            mutated_after["total_passed"] -= 1
            (after_dir / "summary.json").write_text(json.dumps(mutated_after), encoding="utf-8")

            report_path = Path(tmp) / "report.md"
            rc = report_main(["--before", str(before_dir), "--after", str(after_dir), "--out", str(report_path)])
            self.assertEqual(rc, 0)
            md = report_path.read_text(encoding="utf-8")
            self.assertIn("`c05`", md)
            self.assertIn("`c06`", md)
            self.assertIn("BỎ THAY ĐỔI", md)

            clean_md = build_report_markdown(before_summary, after_summary)
            self.assertIn("Không có ca nào bị giảm điểm", clean_md)


if __name__ == "__main__":
    unittest.main()
