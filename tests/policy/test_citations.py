"""Tests for the programmatic [doc#n] citation checker (C1.3, C2.3, feature #6)."""

import unittest

from helpdesk.contracts import Chunk, CitationReport
from helpdesk.rag.citations import MISSING_CITATION_MESSAGE, check_citations, split_claims
from helpdesk.rag.retriever import search_policy

TOP_CHUNKS = [
    Chunk(
        id="warranty#1",
        title="Thời hạn bảo hành phần cứng",
        text="Bảo hành phần cứng 12 tháng kể từ ngày nhận máy cho các lỗi kỹ thuật đủ điều kiện.",
        source="knowledge/policies/warranty.md",
    ),
    Chunk(
        id="warranty#2",
        title="Trường hợp loại trừ bảo hành",
        text="Không áp dụng bảo hành với máy rơi vỡ, vào nước, tự ý tháo sửa hoặc hư hỏng do nguồn điện sai quy cách.",
        source="knowledge/policies/warranty.md",
    ),
    Chunk(
        id="returns#1",
        title="Điều kiện đổi máy trong 7 ngày",
        text="Khách có thể yêu cầu đổi máy cùng SKU trong 7 ngày tính cả ngày nhận nếu nhân viên xác nhận lỗi phần cứng.",
        source="knowledge/policies/returns.md",
    ),
]


class CheckCitationsTests(unittest.TestCase):
    def test_every_claim_with_a_top_3_tag_passes(self):
        answer = (
            "Bảo hành phần cứng 12 tháng kể từ ngày nhận máy [warranty#1]. "
            "Máy rơi vỡ hoặc vào nước không thuộc diện bảo hành [warranty#2]."
        )
        report = check_citations(answer, TOP_CHUNKS)
        self.assertIsInstance(report, CitationReport)
        self.assertTrue(report.ok)
        self.assertEqual(report.missing, [])
        self.assertEqual(report.invalid_ids, [])

    def test_claim_without_any_citation_is_reported_as_missing(self):
        answer = (
            "Bảo hành phần cứng 12 tháng [warranty#1]. "
            "Khách có thể đổi máy trong 7 ngày nếu có lỗi phần cứng."
        )
        report = check_citations(answer, TOP_CHUNKS)
        self.assertFalse(report.ok)
        self.assertEqual(len(report.missing), 1)
        self.assertIn("đổi máy trong 7 ngày", report.missing[0])
        self.assertEqual(report.invalid_ids, [])

    def test_answer_without_any_tag_fails(self):
        report = check_citations("Bảo hành phần cứng 12 tháng kể từ ngày nhận máy.", TOP_CHUNKS)
        self.assertFalse(report.ok)
        self.assertEqual(len(report.missing), 1)
        self.assertEqual(report.invalid_ids, [])

    def test_empty_answer_fails_with_citation_message(self):
        report = check_citations("   \n  ", TOP_CHUNKS)
        self.assertFalse(report.ok)
        self.assertEqual(report.missing, [MISSING_CITATION_MESSAGE])

    def test_fabricated_id_is_reported_invalid(self):
        answer = "Bảo hành phần cứng 24 tháng [warranty#9]."
        report = check_citations(answer, TOP_CHUNKS)
        self.assertFalse(report.ok)
        self.assertEqual(report.invalid_ids, ["warranty#9"])

    def test_id_outside_the_top_3_is_invalid_even_when_it_exists_in_corpus(self):
        # warranty#3 exists in knowledge/policies/warranty.md but is not among this turn's top 3.
        answer = "Cần cung cấp mã đơn khi yêu cầu bảo hành [warranty#3]."
        report = check_citations(answer, TOP_CHUNKS)
        self.assertFalse(report.ok)
        self.assertEqual(report.invalid_ids, ["warranty#3"])
        self.assertEqual(report.missing, [])

    def test_invalid_id_is_listed_once_even_if_repeated(self):
        answer = "Bảo hành 12 tháng [warranty#9]. Riêng máy rơi vỡ thì không [warranty#9]."
        report = check_citations(answer, TOP_CHUNKS)
        self.assertFalse(report.ok)
        self.assertEqual(report.invalid_ids, ["warranty#9"])

    def test_amount_with_dots_is_not_split_into_two_claims(self):
        answer = (
            "Nếu hết hàng cùng SKU, khách được xét hoàn tiền 12.990.000đ theo giá mua [returns#1]. "
            "Số tiền tính trên giá của mặt hàng trong đơn gốc [returns#1]."
        )
        self.assertEqual(len(split_claims(answer)), 2)
        report = check_citations(answer, TOP_CHUNKS)
        self.assertTrue(report.ok)
        self.assertEqual(report.missing, [])
        self.assertEqual(report.invalid_ids, [])

    def test_multiline_bullet_answer_requires_citation_on_each_bullet(self):
        answer = (
            "- Bảo hành phần cứng 12 tháng [warranty#1]\n"
            "- Máy vào nước không được bảo hành [warranty#2]\n"
            "- Cần giữ hoá đơn mua hàng\n"
        )
        report = check_citations(answer, TOP_CHUNKS)
        self.assertFalse(report.ok)
        self.assertEqual(len(report.missing), 1)
        self.assertIn("hoá đơn", report.missing[0])

    def test_offline_policy_answer_from_real_retriever_passes(self):
        chunks = search_policy("Máy được bảo hành bao lâu?", 3)
        primary = chunks[0]
        draft = f"{primary.text} [{primary.id}]"
        report = check_citations(draft, chunks)
        self.assertTrue(report.ok)
        self.assertEqual(primary.id, "warranty#1")


if __name__ == "__main__":
    unittest.main()
