import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from helpdesk.agent import run_agent
from helpdesk.model import ModelReply, OpenAIChat, ToolCall
from helpdesk.tools import TOOLS


def classification(intent="order_status", order_id="TM1001", phone=None):
    return ModelReply(json.dumps({"intent": intent, "order_id": order_id, "phone": phone}))


def tool_request(order_id="TM1001", call_id="call-1"):
    return ModelReply(tool_calls=(ToolCall(call_id, "track_order", json.dumps({"order_id": order_id})),))


class AgentLoopTests(unittest.TestCase):
    def test_introduces_itself_without_calling_model_or_tool(self):
        chat = Mock()
        result = run_agent("bạn là ai", chat)
        self.assertEqual((result.stop_reason, result.steps), ("answered", 0))
        self.assertIn("SAL, trợ lý của CNTNUS Tech", result.answer)
        chat.assert_not_called()

    def test_uses_known_intent_when_model_returns_unknown(self):
        chat = Mock(side_effect=[
            classification("unknown"), tool_request(), ModelReply("Đã kiểm tra."),
        ])
        result = run_agent("tra đơn TM1001 giúp", chat)
        self.assertEqual(result.stop_reason, "answered")
        self.assertEqual(result.intent.intent, "order_status")
        self.assertIn("đang giao", result.answer)

    def test_bare_order_code_goes_directly_to_lookup(self):
        chat = Mock(side_effect=[tool_request(), ModelReply("Đã kiểm tra.")])
        result = run_agent("tm1001", chat)
        self.assertEqual((result.stop_reason, result.steps), ("answered", 2))
        self.assertEqual(result.intent.order_id, "TM1001")
        self.assertIn("đang giao", result.answer)
        self.assertEqual(chat.call_args_list[0].args[1][0]["function"]["name"], "track_order")

    def test_keeps_lookup_kind_for_corrections_without_querying_an_invalid_code(self):
        chat = Mock()
        first = run_agent("tra đơn abc1222 giúp", chat)
        self.assertEqual((first.stop_reason, first.pending_lookup), ("invalid_code", "order_status"))
        self.assertIn("ABC1222", first.answer)
        follow_up = run_agent("đã nói là tra rồi mà", chat, pending_lookup=first.pending_lookup)
        self.assertEqual((follow_up.stop_reason, follow_up.pending_lookup), ("needs_input", "order_status"))
        correction = run_agent("mã là abc1222", chat, pending_lookup=follow_up.pending_lookup)
        self.assertEqual((correction.stop_reason, correction.pending_lookup), ("invalid_code", "order_status"))
        self.assertIn("TM1001", correction.answer)
        chat.assert_not_called()

    def test_passes_tool_observation_and_verifies_final_answer(self):
        chat = Mock(side_effect=[
            classification(phone="0000000000"),
            tool_request(),
            ModelReply("Đơn đã giao ngày 2027-01-01."),
        ])
        result = run_agent("Đơn TM1001 đến đâu rồi, SĐT 0000000000?", chat)
        self.assertEqual((result.stop_reason, result.steps), ("answered", 3))
        self.assertIn("đang giao", result.answer)
        self.assertIn("2026-12-16", result.answer)
        self.assertNotIn("2027-01-01", result.answer)
        messages, offered = chat.call_args.args
        self.assertEqual([item["function"]["name"] for item in offered], ["track_order"])
        self.assertEqual(messages[-2]["tool_calls"][0]["id"], "call-1")
        self.assertEqual(messages[-1]["role"], "tool")
        self.assertEqual(messages[-1]["tool_call_id"], "call-1")
        self.assertNotIn("0000000000", json.dumps(messages) + json.dumps(result.trace))

    def test_stops_before_executing_the_third_normalized_action(self):
        chat = Mock(side_effect=[
            classification(), tool_request(), tool_request("tm1001", "call-2"),
            tool_request(" TM1001 ", "call-3"),
        ])
        lookup = Mock(wraps=TOOLS["track_order"])
        with patch.dict(TOOLS, track_order=lookup):
            result = run_agent("Tra đơn TM1001", chat)
        self.assertEqual((result.stop_reason, result.steps), ("loop_detected", 4))
        self.assertEqual(lookup.call_count, 2)
        self.assertEqual(result.trace[-2]["event"], "repeat_blocked")
        self.assertEqual(result.trace[-2]["occurrences"], 3)

    def test_stops_at_budget_with_detection_disabled(self):
        chat = Mock(side_effect=[classification(), *[tool_request()] * 7])
        lookup = Mock(wraps=TOOLS["track_order"])
        with patch.dict(TOOLS, track_order=lookup):
            result = run_agent("Tra đơn TM1001", chat, repeat_limit=None)
        self.assertEqual((result.stop_reason, result.steps), ("budget_exhausted", 8))
        self.assertEqual(chat.call_count, 8)
        self.assertEqual(lookup.call_count, 7)

    def test_budget_applies_to_classification_and_its_retries(self):
        for chat, budget in (
            (Mock(return_value=classification()), 1),
            (Mock(return_value=ModelReply("{}")), 2),
        ):
            with self.subTest(budget=budget):
                result = run_agent("Tra đơn TM1001", chat, budget=budget)
                self.assertEqual((result.stop_reason, result.steps), ("budget_exhausted", budget))
                self.assertEqual(chat.call_count, budget)

    def test_asks_for_missing_code_or_hands_off_without_tools(self):
        for question, reply, reason in (
            ("Tra đơn giúp mình", classification(order_id=None), "needs_input"),
            ("Laptop LT01 và LT02 còn hàng không?", classification("stock_check", None), "needs_input"),
            ("Hoàn tiền TM1001", classification("refund_request"), "human_handoff"),
        ):
            with self.subTest(question=question):
                chat = Mock(return_value=reply)
                result = run_agent(question, chat)
                self.assertEqual((result.stop_reason, result.steps), (reason, 1))
                self.assertIsNone(chat.call_args.args[1])

    def test_rejects_wrong_tools_codes_and_unverified_answers(self):
        for reply in (
            ModelReply(tool_calls=(ToolCall("x", "read_file", '{"path":".env"}'),)),
            ModelReply(tool_calls=(ToolCall("x", "check_stock", '{"sku":"LT01"}'),)),
            ModelReply(tool_calls=(ToolCall("x", "track_order", '{"path":".env"}'),)),
            ModelReply(tool_calls=tool_request().tool_calls * 2),
            tool_request("TM1002"),
            ModelReply("Đơn đã giao."),
        ):
            with self.subTest(reply=reply):
                lookup = Mock()
                with patch.dict(TOOLS, track_order=lookup, check_stock=lookup):
                    result = run_agent("Tra đơn TM1001", Mock(side_effect=[classification(), reply]))
                self.assertEqual((result.stop_reason, result.steps), ("invalid_action", 2))
                lookup.assert_not_called()
                self.assertNotIn(".env", json.dumps(result.trace))

    def test_returns_tool_error_or_missing_record_as_verified_result(self):
        chat = Mock(side_effect=[classification(order_id="TM9999"), tool_request("TM9999"), ModelReply("Đã giao.")])
        result = run_agent("Tra đơn TM9999", chat)
        self.assertEqual(result.stop_reason, "not_found")
        self.assertIn("TM9999", result.answer)
        self.assertNotIn("Đã giao", result.answer)

        lookup = Mock(return_value={"ok": False, "error": "DATA_ERROR", "hint": "File dữ liệu bị lỗi."})
        with patch.dict(TOOLS, track_order=lookup):
            chat = Mock(side_effect=[classification(), tool_request(), ModelReply("Đã giao.")])
            result = run_agent("Tra đơn TM1001", chat)
        self.assertEqual(result.stop_reason, "tool_error")
        self.assertEqual(result.answer, "File dữ liệu bị lỗi.")

    def test_fails_cleanly_on_schema_errors_and_timeout(self):
        invalid = Mock(return_value=ModelReply("{}"))
        result = run_agent("Tra đơn TM1001", invalid)
        self.assertEqual((result.stop_reason, result.steps), ("schema_error", 3))
        result = run_agent("Tra đơn TM1001", Mock(side_effect=TimeoutError("network detail")))
        self.assertEqual((result.stop_reason, result.steps), ("model_error", 1))
        self.assertNotIn("network detail", json.dumps(result.trace))


def sdk_reply(content=None, calls=None):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=calls))])


class ChatAdapterTests(unittest.TestCase):
    def test_runs_json_tool_protocol_with_a_chat_only_endpoint(self):
        client = Mock()
        create = client.chat.completions.create
        create.side_effect = [
            sdk_reply(classification("stock_check", None).content),
            sdk_reply('{"tool":"check_stock","arguments":{"sku":"LT02"}}'),
            sdk_reply('{"final":"Đã kiểm tra."}'),
        ]
        result = run_agent("Laptop LT02 còn hàng không?", OpenAIChat(client, "Qwen", tool_mode="json"))
        self.assertEqual((result.stop_reason, result.steps), ("answered", 3))
        self.assertIn("hết hàng", result.answer)
        request = create.call_args.kwargs
        self.assertNotIn("tools", request)
        self.assertEqual(set(request["messages"][-1]), {"role", "content"})
        self.assertEqual(request["messages"][-1]["role"], "user")
        self.assertIn('"quantity": 0', request["messages"][-1]["content"])

    def test_runs_native_tool_calls_with_matching_id(self):
        client = Mock()
        create = client.chat.completions.create
        function = SimpleNamespace(name="track_order", arguments='{"order_id":"TM1001"}')
        create.side_effect = [
            sdk_reply(classification().content),
            sdk_reply(calls=[SimpleNamespace(id="native-1", type="function", function=function)]),
            sdk_reply("Đã kiểm tra."),
        ]
        result = run_agent("Tra đơn TM1001", OpenAIChat(client, "Qwen", tool_mode="native"))
        self.assertEqual((result.stop_reason, result.steps), ("answered", 3))
        request = create.call_args.kwargs
        self.assertEqual(request["tools"][0]["function"]["name"], "track_order")
        self.assertEqual(request["messages"][-1]["tool_call_id"], "native-1")
