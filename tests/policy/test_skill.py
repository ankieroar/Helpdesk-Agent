"""Tests for the returns SKILL.md and skill activation logic (C3.1, feature #5)."""

import unittest

from helpdesk.agent import chat
from helpdesk.config import SKILLS_DIR
from helpdesk.contracts import ChatRequest
from helpdesk.runtime.services import fake_services
from helpdesk.skills import load_skill, should_load

SKILL_PATH = SKILLS_DIR / "returns" / "SKILL.md"
REQUIRED_SECTIONS = ("## Mô tả", "## Điều kiện kích hoạt", "## Workflow", "## Đầu ra", "## Bước kiểm")
WORKFLOW_STEPS = (
    "**Chủ đơn**",
    "**Ngày nhận**",
    "**Mặt hàng**",
    "**Lý do**",
    "**Chính sách**",
    "**Tồn kho**",
    "**Đề xuất**",
    "**Dừng chờ duyệt**",
    "**Đọc lại kết quả**",
)


class SkillDocumentTests(unittest.TestCase):
    def test_skill_file_has_metadata_and_required_sections(self):
        text = load_skill("returns")
        self.assertTrue(text.startswith("---\n"))
        frontmatter = text.split("---", 2)[1]
        self.assertIn("name: returns", frontmatter)
        self.assertIn("description:", frontmatter)
        for section in REQUIRED_SECTIONS:
            with self.subTest(section=section):
                self.assertIn(section, text)

    def test_skill_workflow_lists_all_steps_in_order(self):
        text = load_skill("returns")
        positions = [text.index(step) for step in WORKFLOW_STEPS]
        self.assertEqual(positions, sorted(positions))

    def test_skill_documents_trigger_rules_and_policy_citations(self):
        text = load_skill("returns")
        self.assertIn("return_request", text)
        self.assertIn("refund_request", text)
        self.assertIn("không tạo ticket", text.lower())
        self.assertIn("[returns#1]", text)
        self.assertIn("[refunds#1]", text)
        self.assertIn("skill_loaded", text)

    def test_load_skill_is_exactly_file_content(self):
        self.assertEqual(load_skill("returns"), SKILL_PATH.read_text(encoding="utf-8"))
        self.assertEqual(load_skill(), load_skill("returns"))


class SkillLoaderTests(unittest.TestCase):
    def test_load_skill_rejects_unknown_or_unsafe_names(self):
        with self.assertRaises(FileNotFoundError):
            load_skill("unknown")
        for bad_name in ("../returns", "returns/x", "", "Returns"):
            with self.subTest(name=bad_name):
                with self.assertRaises(ValueError):
                    load_skill(bad_name)


class ShouldLoadTests(unittest.TestCase):
    def test_only_action_intents_can_load_the_skill(self):
        self.assertFalse(should_load("policy_question", "Đổi máy TM1015 trong bao lâu?"))
        self.assertFalse(should_load("order_status", "Đơn TM1015 đâu rồi?"))
        self.assertFalse(should_load("stock_check", "LT01 còn hàng không?"))
        self.assertFalse(should_load("unknown", "Xin chào"))
        self.assertTrue(should_load("return_request", "Laptop đơn TM1015 bị lỗi, mình muốn đổi máy."))
        self.assertTrue(should_load("refund_request", "Laptop đơn TM1003 bị lỗi, mình muốn hoàn tiền."))

    def test_policy_only_question_does_not_load_the_skill(self):
        self.assertFalse(should_load("return_request", "Đổi máy trong bao lâu, có cần xác nhận lỗi không?"))
        self.assertFalse(should_load("return_request", "Đổi máy có cần giữ hộp không?"))
        self.assertFalse(should_load("return_request", "Máy bị lỗi thì đổi trong bao lâu?"))
        self.assertFalse(should_load("refund_request", "Điều kiện hoàn tiền khi máy bị lỗi là gì?"))
        self.assertTrue(should_load("return_request", "Mình muốn đổi máy bị lỗi."))
        self.assertTrue(should_load("refund_request", "Đơn TM1003 bị lỗi, mình muốn hoàn tiền."))

    def test_intent_guard_keeps_condition_questions_on_policy_branch(self):
        # Such a question is classified policy_question, so the intent guard blocks the skill.
        self.assertFalse(should_load("policy_question", "Điều kiện hoàn tiền là gì?"))

    def test_matches_fake_services_activation_rules(self):
        services = fake_services()
        texts = (
            "Đổi máy trong bao lâu, có cần xác nhận lỗi không?",
            "Laptop đơn TM1015 bị lỗi phần cứng, mình muốn đổi máy.",
            "Hoàn tiền đơn TM1003 giúp mình.",
            "Mình muốn đổi máy.",
            "Chính sách đổi trả thế nào?",
        )
        for intent in ("return_request", "refund_request", "policy_question"):
            for text in texts:
                with self.subTest(intent=intent, text=text):
                    self.assertEqual(should_load(intent, text), services.should_load_skill(intent, text))


class SkillWiringTests(unittest.TestCase):
    def test_chat_emits_skill_loaded_only_for_real_return_requests(self):
        services = fake_services()
        services.should_load_skill = should_load
        services.load_skill = load_skill

        action = chat(
            ChatRequest(
                customer_id="KH014",
                session_id="s14",
                question="Laptop đơn TM1015 bị lỗi phần cứng, mình muốn đổi máy.",
            ),
            services,
        )
        self.assertEqual(action.status, "pending_approval")
        self.assertTrue(any(e.get("event") == "skill_loaded" for e in action.trace))
        self.assertEqual(len(services.state.tickets), 1)
        self.assertEqual(len(services.state.ledger), 0)

        policy_only = chat(
            ChatRequest(
                customer_id="KH001",
                session_id="s1",
                question="Đổi máy trong bao lâu, có cần xác nhận lỗi không?",
            ),
            services,
        )
        self.assertEqual(policy_only.status, "answered")
        self.assertFalse(any(e.get("event") == "skill_loaded" for e in policy_only.trace))
        self.assertIn("[returns#1]", policy_only.answer)
        self.assertEqual(len(services.state.tickets), 1)


if __name__ == "__main__":
    unittest.main()
