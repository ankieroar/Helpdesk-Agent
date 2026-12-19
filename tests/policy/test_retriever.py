"""Tests for the Markdown policy loader, BM25 retriever, and golden Recall@3 (C1.1–C1.3, C2.1, C2.2)."""

import json
import tempfile
import unittest
from pathlib import Path

from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever

from helpdesk.config import DATA_DIR, KNOWLEDGE_DIR, ROOT_DIR
from helpdesk.contracts import Chunk
from helpdesk.rag.loader import load_documents
from helpdesk.rag.retriever import BM25Retriever, search_policy

GOLDEN_PATH = ROOT_DIR / "evals" / "retrieval" / "golden.json"
KNOWLEDGE_FILES = (
    "policies/delivery.md",
    "policies/warranty.md",
    "policies/returns.md",
    "policies/refunds.md",
    "policies/benefits.md",
    "faq/products.md",
)


class LoaderTests(unittest.TestCase):
    def test_knowledge_has_the_six_policy_documents(self):
        for relative in KNOWLEDGE_FILES:
            with self.subTest(file=relative):
                path = KNOWLEDGE_DIR / relative
                self.assertTrue(path.is_file(), path)
                headings = [
                    line for line in path.read_text(encoding="utf-8").splitlines()
                    if line.startswith("## ")
                ]
                self.assertGreaterEqual(len(headings), 3)
                self.assertLessEqual(len(headings), 6)

    def test_load_documents_returns_document_chunks_with_contract_metadata(self):
        documents = load_documents(KNOWLEDGE_DIR)
        self.assertGreaterEqual(len(documents), 18)
        for document in documents:
            with self.subTest(chunk=document.metadata.get("id")):
                self.assertIsInstance(document, Document)
                self.assertTrue(document.page_content.strip())
                self.assertEqual(set(document.metadata), {"id", "title", "source"})
                self.assertRegex(document.metadata["id"], r"^[a-z]+#[1-9][0-9]*$")
                self.assertTrue(document.metadata["source"].startswith("knowledge/"))
                self.assertTrue(Path(document.metadata["source"]).is_file())

    def test_ids_are_stable_and_ordered_by_section_inside_each_file(self):
        documents = load_documents(KNOWLEDGE_DIR)
        ids = [document.metadata["id"] for document in documents]
        self.assertEqual(len(ids), len(set(ids)))
        for expected in (
            "warranty#1", "warranty#2", "returns#1", "refunds#1",
            "delivery#1", "benefits#1", "products#1",
        ):
            with self.subTest(chunk=expected):
                self.assertIn(expected, ids)

        warranty = [d for d in documents if d.metadata["id"].startswith("warranty#")]
        self.assertEqual([d.metadata["id"] for d in warranty], [
            f"warranty#{n}" for n in range(1, len(warranty) + 1)
        ])
        first = warranty[0]
        self.assertEqual(first.metadata["title"], "Thời hạn bảo hành phần cứng")
        self.assertEqual(first.metadata["source"], "knowledge/policies/warranty.md")
        self.assertIn("12 tháng", first.page_content)

    def test_loader_never_reads_data_directory(self):
        with self.assertRaises(ValueError):
            load_documents(DATA_DIR)
        with self.assertRaises(ValueError):
            load_documents(ROOT_DIR)

    def test_loader_reads_only_markdown_files_in_the_given_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "knowledge"
            (root / "policies").mkdir(parents=True)
            (root / "policies" / "sample.md").write_text(
                "# Chính sách mẫu\n\n## Đoạn một\nNội dung một.\n\n## Đoạn hai\nNội dung hai.\n",
                encoding="utf-8",
            )
            (root / "policies" / "orders.json").write_text(
                '[{"order_id": "TM1001"}]', encoding="utf-8"
            )
            (root / "policies" / ".hidden.md").write_text("## Ẩn\nKhông đọc.\n", encoding="utf-8")

            documents = load_documents(root)
            self.assertEqual([d.metadata["id"] for d in documents], ["sample#1", "sample#2"])
            self.assertEqual(documents[0].metadata["title"], "Đoạn một")
            self.assertEqual(documents[0].metadata["source"], f"{root.name}/policies/sample.md")

    def test_heading_like_lines_inside_code_fences_stay_in_one_chunk(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "knowledge"
            root.mkdir()
            (root / "sample.md").write_text(
                "# Mẫu\n\n## Phần một\nTrước.\n```markdown\n## Không phải tiêu đề\n```\nSau.\n",
                encoding="utf-8",
            )
            documents = load_documents(root)
            self.assertEqual(len(documents), 1)
            self.assertEqual(documents[0].metadata["title"], "Phần một")
            self.assertIn("## Không phải tiêu đề", documents[0].page_content)

    def test_missing_directory_raises_file_not_found(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                load_documents(Path(directory) / "missing")


class RetrieverTests(unittest.TestCase):
    def test_bm25_retriever_is_a_langchain_core_retriever(self):
        retriever = BM25Retriever(documents=load_documents(KNOWLEDGE_DIR), k=3)
        self.assertIsInstance(retriever, BaseRetriever)
        results = retriever.invoke("Máy được bảo hành bao lâu?")
        self.assertTrue(results)
        self.assertIsInstance(results[0], Document)
        self.assertEqual(results[0].metadata["id"], "warranty#1")
        self.assertLessEqual(len(results), 3)

    def test_warranty_question_returns_warranty_1_in_top_3(self):
        chunk_ids = [chunk.id for chunk in search_policy("Máy được bảo hành bao lâu?", 3)]
        self.assertIn("warranty#1", chunk_ids)
        self.assertEqual(chunk_ids[0], "warranty#1")

    def test_policy_questions_hit_the_expected_sections(self):
        cases = (
            ("Loại trừ bảo hành gồm những gì?", "warranty#2"),
            ("Đổi máy trong bao lâu, có cần xác nhận lỗi không?", "returns#1"),
            ("Điều kiện hoàn tiền là gì?", "refunds#1"),
            ("Hỗ trợ cài đặt ban đầu thế nào?", "benefits#1"),
            ("Nâng cấp RAM cho máy LT01 có được không?", "products#1"),
        )
        for question, expected in cases:
            with self.subTest(question=question):
                self.assertEqual(search_policy(question, 3)[0].id, expected)

    def test_accent_insensitive_query_still_retrieves_warranty_1(self):
        self.assertEqual(search_policy("bao hanh bao lau", 3)[0].id, "warranty#1")

    def test_loaded_warranty_1_text_matches_the_shared_fixture(self):
        fixtures = Path(__file__).resolve().parents[1] / "fixtures" / "chunks.json"
        expected = json.loads(fixtures.read_text(encoding="utf-8"))[0]
        loaded = next(
            document
            for document in load_documents(KNOWLEDGE_DIR)
            if document.metadata["id"] == "warranty#1"
        )
        self.assertEqual(loaded.page_content, expected["text"])
        self.assertEqual(loaded.metadata["title"], expected["title"])
        self.assertEqual(loaded.metadata["source"], expected["source"])

    def test_natural_phrasings_still_reach_the_right_policy_section(self):
        cases = (
            ("Giao hàng mất bao lâu?", "delivery#1"),
            ("Giao hàng nội thành mấy ngày?", "delivery#1"),
            ("Mua laptop được bảo hành mấy tháng?", "warranty#1"),
            ("Máy lỗi thì được đổi trong mấy ngày?", "returns#1"),
            ("Hết hàng cùng SKU thì sao?", "refunds#1"),
            ("Cài đặt ban đầu có mất phí không?", "benefits#1"),
            ("Giá máy LT01 bao nhiêu?", None),
            ("Đơn TM1001 đang ở đâu?", None),
        )
        for question, expected in cases:
            with self.subTest(question=question):
                chunk_ids = [chunk.id for chunk in search_policy(question, 3)]
                if expected is None:
                    self.assertEqual(chunk_ids, [])
                else:
                    self.assertEqual(chunk_ids[0], expected)

    def test_return_flow_query_covers_returns_and_refunds(self):
        chunk_ids = [chunk.id for chunk in search_policy("đổi máy hoàn tiền 7 ngày", 3)]
        self.assertIn("returns#1", chunk_ids)
        self.assertIn("refunds#1", chunk_ids)

    def test_off_topic_policy_question_returns_no_chunks_for_handoff(self):
        for question in (
            "Chính sách thuê máy theo giờ của cửa hàng như thế nào?",
            "Thủ tục mua trả góp thế nào?",
            "Tôi muốn thuê máy theo giờ",
        ):
            with self.subTest(question=question):
                self.assertEqual(search_policy(question, 3), [])

    def test_search_policy_respects_k_and_returns_contract_chunks(self):
        self.assertEqual(search_policy("Máy được bảo hành bao lâu?", 0), [])
        chunks = search_policy("Hỗ trợ cài đặt ban đầu thế nào?", 2)
        self.assertLessEqual(len(chunks), 2)
        for chunk in chunks:
            with self.subTest(chunk=chunk.id):
                self.assertIsInstance(chunk, Chunk)
                self.assertTrue(chunk.title)
                self.assertTrue(chunk.text)
                self.assertTrue(chunk.source)
        self.assertLessEqual(len(search_policy("Máy được bảo hành bao lâu?", 99)), 19)


class GoldenRetrievalTests(unittest.TestCase):
    def test_golden_has_eight_questions_and_ids_exist_in_corpus(self):
        golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        self.assertEqual(len(golden), 8)
        corpus_ids = {document.metadata["id"] for document in load_documents(KNOWLEDGE_DIR)}
        for case in golden:
            with self.subTest(case=case["id"]):
                self.assertTrue(case["question"].strip())
                self.assertTrue(case["expected_ids"])
                for expected in case["expected_ids"]:
                    self.assertIn(expected, corpus_ids)

    def test_recall_at_3_is_full_on_the_golden_set(self):
        golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        recalls = []
        for case in golden:
            with self.subTest(case=case["id"]):
                top_ids = [chunk.id for chunk in search_policy(case["question"], 3)]
                expected = case["expected_ids"]
                recall = sum(1 for cid in expected if cid in top_ids) / len(expected)
                recalls.append(recall)
                self.assertEqual(recall, 1.0, f"{case['question']} -> {top_ids}")
        self.assertEqual(sum(recalls) / len(recalls), 1.0)


if __name__ == "__main__":
    unittest.main()
