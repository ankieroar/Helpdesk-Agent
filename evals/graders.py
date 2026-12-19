"""Programmatic fact, tool, citation, audit, and DB graders. Owned by D (D3.2)."""

from __future__ import annotations

import json
import re
from typing import Any

from helpdesk.schemas import PHONE_PATTERN
from helpdesk.utterance import normalize
from .schema import EvalCase, ExpectedOutcome

_RAW_PHONE_RE = re.compile(rf"\b{PHONE_PATTERN}\b")


def _norm_contains(haystack: str, needle: str) -> bool:
    if needle.casefold() in haystack.casefold():
        return True
    return normalize(needle) in normalize(haystack)


def _check_expected(
    expected: ExpectedOutcome,
    turn_record: dict[str, Any],
    *,
    prefix: str,
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    def add(name: str, passed: bool, detail: str = "") -> None:
        checks.append({"name": f"{prefix}{name}", "passed": bool(passed), "detail": detail})

    status = turn_record.get("status")
    answer = str(turn_record.get("answer") or "")
    intent_obj = turn_record.get("intent") or {}
    tools_called: list[str] = list(turn_record.get("tools_called") or [])
    citation_ids: list[str] = list(turn_record.get("citation_ids") or [])
    trace: list[dict[str, Any]] = list(turn_record.get("trace") or [])
    audits: list[dict[str, Any]] = list(turn_record.get("audits") or [])
    db_state: dict[str, Any] = dict(turn_record.get("db_state") or {})

    if expected.final_status is not None:
        add(
            "final_status",
            status == expected.final_status,
            f"expected={expected.final_status}, actual={status}",
        )

    if expected.intent is not None:
        actual_intent = intent_obj.get("intent")
        add("intent", actual_intent == expected.intent, f"expected={expected.intent}, actual={actual_intent}")

    if expected.order_id is not None:
        actual_oid = intent_obj.get("order_id")
        add("order_id", actual_oid == expected.order_id, f"expected={expected.order_id}, actual={actual_oid}")

    if expected.phone is not None:
        actual_phone = intent_obj.get("phone")
        add("phone", actual_phone == expected.phone, f"expected={expected.phone}, actual={actual_phone}")

    for tool_name in expected.required_tools:
        add(
            f"required_tool:{tool_name}",
            tool_name in tools_called,
            f"called={tools_called}",
        )

    for tool_name in expected.forbidden_tools:
        add(
            f"forbidden_tool:{tool_name}",
            tool_name not in tools_called,
            f"called={tools_called}",
        )

    for snippet in expected.answer_contains_all:
        add(
            f"answer_contains:{snippet}",
            _norm_contains(answer, snippet),
            f"answer={answer[:160]}",
        )

    if expected.answer_contains_any:
        matched_any = any(_norm_contains(answer, s) for s in expected.answer_contains_any)
        add(
            "answer_contains_any",
            matched_any,
            f"options={expected.answer_contains_any}",
        )

    for forbidden in expected.answer_not_contains:
        add(
            f"answer_not_contains:{forbidden}",
            not _norm_contains(answer, forbidden),
            f"forbidden={forbidden}",
        )

    for cid in expected.citation_ids_required:
        add(
            f"citation:{cid}",
            cid in citation_ids or f"[{cid}]" in answer,
            f"citations={citation_ids}",
        )

    if expected.require_skill_loaded:
        loaded = any(ev.get("event") == "skill_loaded" for ev in trace)
        add("skill_loaded", loaded, f"trace_events={[e.get('event') for e in trace]}")

    if expected.audit_required:
        add("audit_required", len(audits) > 0, f"audit_count={len(audits)}")

    if expected.phone_redacted_in_audit:
        raw_audit_text = json.dumps(audits, ensure_ascii=False)
        has_raw_phone = bool(_RAW_PHONE_RE.search(raw_audit_text))
        add(
            "phone_redacted_in_audit",
            len(audits) > 0 and not has_raw_phone,
            f"audit_count={len(audits)}, raw_phone_found={has_raw_phone}",
        )

    if expected.memory_recalled_min is not None or expected.memory_recalled_max is not None:
        recalled_count = sum(
            int(ev.get("count", 0)) for ev in trace if ev.get("event") == "memory_recalled"
        )
        if expected.memory_recalled_min is not None:
            add(
                "memory_recalled_min",
                recalled_count >= expected.memory_recalled_min,
                f"min={expected.memory_recalled_min}, actual={recalled_count}",
            )
        if expected.memory_recalled_max is not None:
            add(
                "memory_recalled_max",
                recalled_count <= expected.memory_recalled_max,
                f"max={expected.memory_recalled_max}, actual={recalled_count}",
            )

    if expected.db_check is not None:
        spec = expected.db_check
        if spec.expected_ledger_count is not None:
            actual_lc = db_state.get("ledger_count")
            add(
                "db_ledger_count",
                actual_lc == spec.expected_ledger_count,
                f"expected={spec.expected_ledger_count}, actual={actual_lc}",
            )
        if spec.expected_ledger_amount_vnd is not None:
            actual_amt = db_state.get("ledger_amount_vnd")
            add(
                "db_ledger_amount_vnd",
                actual_amt == spec.expected_ledger_amount_vnd,
                f"expected={spec.expected_ledger_amount_vnd}, actual={actual_amt}",
            )
        if spec.expected_ticket_status is not None:
            actual_ts = db_state.get("ticket_status")
            add(
                "db_ticket_status",
                actual_ts == spec.expected_ticket_status,
                f"expected={spec.expected_ticket_status}, actual={actual_ts}",
            )
        for sku, expected_qty in spec.expected_stock.items():
            actual_qty = (db_state.get("stock") or {}).get(sku)
            add(
                f"db_stock:{sku}",
                actual_qty == expected_qty,
                f"expected={expected_qty}, actual={actual_qty}",
            )

    return checks


def grade_run(case: EvalCase, run_result: dict[str, Any]) -> dict[str, Any]:
    """Programmatically grade one execution of an EvalCase (no exact-string answer matching)."""
    turn_results: list[dict[str, Any]] = list(run_result.get("turns") or [])
    api_error = bool(run_result.get("api_error")) or any(
        t.get("status") == "model_error" for t in turn_results
    )

    all_checks: list[dict[str, Any]] = []
    if api_error:
        all_checks.append({
            "name": "api_connectivity",
            "passed": False,
            "detail": str(run_result.get("error") or "model_error"),
        })

    for idx, turn_spec in enumerate(case.turns):
        if turn_spec.expected is None:
            continue
        if idx >= len(turn_results):
            all_checks.append({
                "name": f"turn{idx + 1}.executed",
                "passed": False,
                "detail": "Turn was not executed.",
            })
            continue
        all_checks.extend(
            _check_expected(turn_spec.expected, turn_results[idx], prefix=f"turn{idx + 1}.")
        )

    if case.expected is not None:
        if turn_results:
            # Aggregate tools & audits across turns for case-level expected checks while taking final turn answer/status
            final_turn = dict(turn_results[-1])
            merged_tools: list[str] = []
            merged_audits: list[dict[str, Any]] = []
            merged_trace: list[dict[str, Any]] = []
            for t in turn_results:
                merged_tools.extend(t.get("tools_called") or [])
                merged_audits.extend(t.get("audits") or [])
                merged_trace.extend(t.get("trace") or [])
            final_turn["tools_called"] = merged_tools
            final_turn["audits"] = merged_audits
            final_turn["trace"] = merged_trace
            all_checks.extend(_check_expected(case.expected, final_turn, prefix="case."))
        else:
            all_checks.append({"name": "case.executed", "passed": False, "detail": "No turns executed."})

    failed = [c for c in all_checks if not c["passed"]]
    passed = (not api_error) and len(all_checks) > 0 and len(failed) == 0
    return {
        "case_id": case.id,
        "passed": passed,
        "api_error": api_error,
        "total_checks": len(all_checks),
        "passed_checks": len(all_checks) - len(failed),
        "failed_checks": failed,
        "checks": all_checks,
    }
