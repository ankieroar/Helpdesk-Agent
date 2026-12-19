import json
import unittest
from unittest.mock import Mock

from pydantic import ValidationError

from helpdesk.classifier import ClassificationError, classify
from helpdesk.schemas import IntentResult


def response(intent="order_status", order_id=None, phone=None):
    return json.dumps({"intent": intent, "order_id": order_id, "phone": phone})


class IntentResultTests(unittest.TestCase):
    def test_normalizes_order_id_and_preserves_phone(self):
        result = IntentResult.model_validate_json(response(order_id=" tm1001 ", phone=" 0000000000 "))
        self.assertEqual(result.order_id, "TM1001")
        self.assertEqual(result.phone, "0000000000")

    def test_nullable_fields_are_required_and_extra_fields_are_rejected(self):
        for payload in (
            '{"intent":"order_status","order_id":null}',
            '{"intent":"order_status","phone":null}',
            '{"intent":"order_status","order_id":null,"phone":null,"sku":"LT01"}',
        ):
            with self.subTest(payload=payload), self.assertRaises(ValidationError):
                IntentResult.model_validate_json(payload)

    def test_invalid_labels_and_identifiers_are_rejected(self):
        for payload in (
            response(intent="shipping"),
            response(order_id="TM123"),
            response(phone=1234567890),
            response(phone="0123"),
        ):
            with self.subTest(payload=payload), self.assertRaises(ValidationError):
                IntentResult.model_validate_json(payload)


class ClassifyTests(unittest.TestCase):
    def test_accepts_all_six_labels_with_scripted_model(self):
        for question, intent in (
            ("Đơn của mình giao đến đâu rồi?", "order_status"),
            ("Laptop LT01 còn hàng không?", "stock_check"),
            ("Bảo hành laptop bao lâu?", "policy_question"),
            ("Mình muốn đổi laptop.", "return_request"),
            ("Mình muốn được hoàn tiền.", "refund_request"),
            ("Hôm nay thời tiết thế nào?", "unknown"),
        ):
            with self.subTest(intent=intent):
                complete = Mock(return_value=response(intent))
                self.assertEqual(classify(question, complete).model_dump(), {
                    "intent": intent, "order_id": None, "phone": None
                })
                complete.assert_called_once()
                self.assertEqual(complete.call_args.args[1], question)

    def test_retries_malformed_json_and_invented_values(self):
        complete = Mock(side_effect=[
            "invalid JSON",
            response(order_id="TM1002", phone="0000000001"),
            response(order_id="tm1001", phone="0000000000"),
        ])
        result = classify("Tra tm1001, SĐT 0000000000.", complete)
        self.assertEqual(result.order_id, "TM1001")
        self.assertEqual(result.phone, "0000000000")
        self.assertEqual(complete.call_count, 3)

    def test_retries_missing_identifier_from_the_original_question(self):
        complete = Mock(side_effect=[response(), response(order_id="TM1001")])
        self.assertEqual(classify("Tra TM1001.", complete).order_id, "TM1001")
        self.assertEqual(complete.call_count, 2)

    def test_stops_after_two_retries(self):
        complete = Mock(return_value="{}")
        with self.assertRaisesRegex(ClassificationError, "schema_error"):
            classify("Tra đơn giúp mình.", complete)
        self.assertEqual(complete.call_count, 3)

    def test_can_disable_retries(self):
        complete = Mock(return_value="{}")
        with self.assertRaises(ClassificationError):
            classify("Tra đơn giúp mình.", complete, max_retries=0)
        complete.assert_called_once()
