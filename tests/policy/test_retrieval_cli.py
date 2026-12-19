"""Tests for the Recall@3 retrieval evaluation CLI (C3.3)."""

import json
import tempfile
import unittest
from pathlib import Path

from evals.retrieval.__main__ import build_report, evaluate, main, mean_recall

GOLDEN_PATH = Path(__file__).resolve().parents[2] / "evals" / "retrieval" / "golden.json"


class RetrievalCliTests(unittest.TestCase):
    def test_evaluate_returns_eight_cases_with_full_recall(self):
        results = evaluate(GOLDEN_PATH, 3)
        self.assertEqual(len(results), 8)
        for case in results:
            with self.subTest(case=case["id"]):
                self.assertTrue(case["retrieved_ids"])
                self.assertLessEqual(len(case["retrieved_ids"]), 3)
                self.assertEqual(case["recall"], 1.0)
        self.assertEqual(mean_recall(results), 1.0)

    def test_main_writes_results_and_report(self):
        with tempfile.TemporaryDirectory() as directory:
            out_dir = Path(directory) / "retrieval"
            exit_code = main(["--golden", str(GOLDEN_PATH), "--out", str(out_dir), "--k", "3"])
            self.assertEqual(exit_code, 0)

            payload = json.loads((out_dir / "results.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["k"], 3)
            self.assertEqual(payload["recall_at_k"], 1.0)
            self.assertEqual(len(payload["cases"]), 8)

            report = (out_dir / "report.md").read_text(encoding="utf-8")
            self.assertIn("Recall@3", report)
            self.assertIn("1.000", report)
            self.assertIn("warranty#1", report)

    def test_report_marks_missing_retrieval_as_empty(self):
        results = [
            {
                "id": "q99",
                "topic": "thử",
                "question": "Câu thử?",
                "expected_ids": ["warranty#1"],
                "retrieved_ids": [],
                "hits": 0,
                "recall": 0.0,
            }
        ]
        report = build_report(results, 3, 0.0, GOLDEN_PATH)
        self.assertIn("không có", report)
        self.assertIn("0.000", report)


if __name__ == "__main__":
    unittest.main()
