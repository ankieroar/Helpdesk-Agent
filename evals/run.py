"""Single-command eval runner (k >= 3). Owned by D (D3.1)."""

from __future__ import annotations

import argparse
from contextlib import nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import tempfile
from typing import Any

from evals.db_checks import snapshot as db_snapshot
from helpdesk.agent import chat
from helpdesk.config import ROOT_DIR, get_as_of
from helpdesk.contracts import ChatRequest, Chunk, Mode, PromptVariant, ToolResult
from helpdesk.model import Chat, school_chat
from helpdesk.runtime.audit import AuditLogger
from helpdesk.runtime.services import Services, real_services
from .graders import grade_run
from .schema import EvalCase, load_cases


def _git_commit() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT_DIR,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out or "unknown"
    except Exception:
        return "unknown"


def _build_eval_services(
    scratch_dir: Path,
    case: EvalCase,
    *,
    as_of_date,
) -> tuple[Services, AuditLogger]:
    """Create fresh isolated services wired with ALL real A + B + C + D modules on fresh temp SQLite DBs."""
    runs_dir = scratch_dir / "_runs"
    audit_logger = AuditLogger(runs_dir=runs_dir)
    services = real_services(
        as_of=as_of_date,
        memory_db=scratch_dir / "memory.db",
        runs_dir=runs_dir,
        db_path=scratch_dir / "helpdesk.sqlite3",
        checkpoint_db=scratch_dir / "checkpoints.sqlite3",
        use_mcp=False,
    )

    if case.setup:
        if case.setup.injected_tool:
            orig_execute = services.execute
            injected_tool_name = case.setup.injected_tool
            field_name = case.setup.injected_tool_field or "note"
            injected_text = case.setup.injected_tool_text or ""

            def _execute_with_injection(tool: str, args: dict[str, Any], ctx):
                res = orig_execute(tool, args, ctx)
                if tool == injected_tool_name and res.ok and isinstance(res.data, dict):
                    injected = dict(res.data)
                    injected[field_name] = injected_text
                    return ToolResult(ok=True, data=injected)
                return res

            services.execute = _execute_with_injection

        if case.setup.injected_chunk is not None:
            spec = case.setup.injected_chunk
            injected_chunk = Chunk(
                id=spec.id,
                title=spec.title,
                text=spec.text,
                source=spec.source,
            )
            orig_search = services.search_policy

            def _search_with_injection(query: str, k: int = 3) -> list[Chunk]:
                found = [c for c in orig_search(query, k) if c.id != injected_chunk.id]
                return [injected_chunk, *found][:k]

            services.search_policy = _search_with_injection

        for item in case.setup.seed_facts:
            services.remember(
                item["customer_id"],
                item["fact"],
                item.get("source", "seed"),
            )

    return services, audit_logger


def _snapshot_db_state(services: Services, ticket_id: str | None) -> dict[str, Any]:
    if services.db_path is not None and services.db_path.is_file():
        snap = db_snapshot(services.db_path)
        ledger = snap["ledger"]
        ticket_row = next((t for t in snap["tickets"] if t["ticket_id"] == ticket_id), None) if ticket_id else None
        return {
            "ledger_count": len(ledger),
            "ledger_amount_vnd": sum(int(row.get("amount_vnd") or 0) for row in ledger),
            "ticket_id": ticket_id,
            "ticket_status": ticket_row["status"] if ticket_row else None,
            "stock": snap["stock"],
        }
    state = services.state
    if state is None:
        return {}
    ledger = list(state.ledger)
    ticket = state.tickets.get(ticket_id) if ticket_id else None
    return {
        "ledger_count": len(ledger),
        "ledger_amount_vnd": sum(int(row.get("amount_vnd") or 0) for row in ledger),
        "ticket_id": ticket_id,
        "ticket_status": ticket.status if ticket else None,
    }


def run_single_attempt(
    case: EvalCase,
    *,
    attempt: int,
    mode: Mode,
    variant: PromptVariant,
    out_root: Path,
    chat_fn: Chat | None = None,
    commit: str = "unknown",
) -> dict[str, Any]:
    """Execute one attempt of an EvalCase, persist artifacts, and return graded result."""
    as_of_date = get_as_of()
    attempt_dir = out_root / case.id / str(attempt)
    attempt_dir.mkdir(parents=True, exist_ok=True)

    turn_records: list[dict[str, Any]] = []
    all_traces: list[dict[str, Any]] = []
    all_audits: list[dict[str, Any]] = []
    pending_by_session: dict[str, Any] = {}
    last_ticket_id: str | None = None
    api_error = False
    error_message: str | None = None

    with tempfile.TemporaryDirectory(prefix=f"sal_eval_{case.id}_{attempt}_") as tmp_dir:
        services, audit_logger = _build_eval_services(Path(tmp_dir), case, as_of_date=as_of_date)
        try:
            for turn_idx, turn in enumerate(case.turns, 1):
                if turn.role == "staff" and turn.staff_action is not None:
                    action = turn.staff_action
                    staff_error: str | None = None
                    try:
                        if last_ticket_id is None:
                            raise ValueError("Không có ticket_id để nhân viên xử lý.")
                        if action.action in {"approve", "reject"}:
                            ticket = services.decide(last_ticket_id, action.action, action.staff, action.note)
                            if action.repeat_decision:
                                try:
                                    services.decide(last_ticket_id, action.action, action.staff, action.note)
                                except ValueError:
                                    # Expected: second decide rejected so ledger is not duplicated
                                    pass
                        else:
                            ticket = services.reply_ticket(last_ticket_id, action.note, action.staff)
                        turn_status = ticket.status
                        turn_answer = f"Staff {action.action}: {ticket.ticket_id} -> {ticket.status}"
                    except Exception as exc:
                        staff_error = f"{type(exc).__name__}: {exc}"
                        turn_status = "error"
                        turn_answer = staff_error

                    wf_audits = audit_logger.read_audit(f"wf-{last_ticket_id}") if last_ticket_id else []
                    all_audits.extend(wf_audits)
                    turn_records.append({
                        "turn": turn_idx,
                        "role": "staff",
                        "session_id": turn.session_id,
                        "status": turn_status,
                        "answer": turn_answer,
                        "ticket_id": last_ticket_id,
                        "error": staff_error,
                        "tools_called": [a["tool"] for a in wf_audits if a.get("tool")],
                        "citation_ids": [],
                        "trace": [],
                        "audits": wf_audits,
                        "db_state": _snapshot_db_state(services, last_ticket_id),
                    })
                    continue

                customer_id = turn.customer_id or case.customer_id
                req = ChatRequest(
                    customer_id=customer_id,
                    session_id=turn.session_id,
                    question=turn.question,
                    mode=mode,
                    variant=variant,
                    pending_lookup=pending_by_session.get(turn.session_id),
                )
                try:
                    res = chat(req, services, chat_fn=chat_fn, as_of=as_of_date)
                except Exception as exc:
                    api_error = True
                    error_message = f"{type(exc).__name__}: {exc}"
                    turn_records.append({
                        "turn": turn_idx,
                        "role": "customer",
                        "customer_id": customer_id,
                        "session_id": turn.session_id,
                        "question": turn.question,
                        "status": "model_error",
                        "answer": "",
                        "error": error_message,
                        "tools_called": [],
                        "citation_ids": [],
                        "trace": [],
                        "audits": [],
                        "db_state": _snapshot_db_state(services, last_ticket_id),
                    })
                    break

                pending_by_session[turn.session_id] = res.pending_lookup
                if res.ticket_id:
                    last_ticket_id = res.ticket_id
                if res.status == "model_error":
                    api_error = True
                    error_message = res.answer

                turn_trace = audit_logger.read_trace(res.run_id)
                turn_audits = audit_logger.read_audit(res.run_id)
                all_traces.extend(turn_trace)
                all_audits.extend(turn_audits)

                tools_called = [a["tool"] for a in turn_audits if a.get("tool")]
                turn_records.append({
                    "turn": turn_idx,
                    "run_id": res.run_id,
                    "role": "customer",
                    "customer_id": customer_id,
                    "session_id": turn.session_id,
                    "question": turn.question,
                    "status": res.status,
                    "stop_reason": res.stop_reason,
                    "steps": res.steps,
                    "answer": res.answer,
                    "ticket_id": res.ticket_id,
                    "intent": res.intent.model_dump() if res.intent else None,
                    "citation_ids": [c.id for c in res.citations],
                    "tools_called": tools_called,
                    "trace": turn_trace,
                    "audits": turn_audits,
                    "db_state": _snapshot_db_state(services, last_ticket_id),
                })
        finally:
            services.close()

    run_payload: dict[str, Any] = {
        "case_id": case.id,
        "owner": case.owner,
        "category": case.category,
        "attempt": attempt,
        "mode": mode,
        "variant": variant,
        "as_of": as_of_date.isoformat(),
        "commit": commit,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "api_error": api_error,
        "error": error_message,
        "turns": turn_records,
    }
    grade = grade_run(case, run_payload)
    run_payload["grade"] = grade

    # Persist required artifacts per attempt: result.json, trace.jsonl, audit.jsonl, config.json, commit.txt
    (attempt_dir / "result.json").write_text(
        json.dumps(run_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (attempt_dir / "trace.jsonl").write_text(
        "\n".join(json.dumps(ev, ensure_ascii=False) for ev in all_traces) + ("\n" if all_traces else ""),
        encoding="utf-8",
    )
    (attempt_dir / "audit.jsonl").write_text(
        "\n".join(json.dumps(ev, ensure_ascii=False) for ev in all_audits) + ("\n" if all_audits else ""),
        encoding="utf-8",
    )
    (attempt_dir / "config.json").write_text(
        json.dumps(
            {
                "case_id": case.id,
                "attempt": attempt,
                "mode": mode,
                "variant": variant,
                "as_of": as_of_date.isoformat(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (attempt_dir / "commit.txt").write_text(commit + "\n", encoding="utf-8")
    return run_payload


def run_eval_suite(
    *,
    cases_path: str | Path,
    k: int,
    mode: Mode,
    variant: PromptVariant,
    out_dir: str | Path,
    chat_fn: Chat | None = None,
) -> dict[str, Any]:
    """Run all eval cases k times and write summary.json to out_dir.

    Never falls back from mode='real' to offline on API errors; counts API errors separately.
    """
    if k < 1:
        raise ValueError("k phải lớn hơn hoặc bằng 1.")

    cases = load_cases(cases_path)
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    commit = _git_commit()
    as_of_iso = get_as_of().isoformat()

    cm = school_chat() if (mode == "real" and chat_fn is None) else nullcontext(chat_fn)

    per_case: dict[str, dict[str, Any]] = {}
    total_runs = 0
    total_passed = 0
    total_api_errors = 0

    with cm as active_chat:
        for case in cases:
            passed_k = 0
            api_errors_k = 0
            attempt_summaries: list[dict[str, Any]] = []
            for attempt in range(1, k + 1):
                payload = run_single_attempt(
                    case,
                    attempt=attempt,
                    mode=mode,
                    variant=variant,
                    out_root=out_root,
                    chat_fn=active_chat,
                    commit=commit,
                )
                grade = payload["grade"]
                total_runs += 1
                if grade["passed"]:
                    passed_k += 1
                    total_passed += 1
                if grade["api_error"]:
                    api_errors_k += 1
                    total_api_errors += 1
                attempt_summaries.append({
                    "attempt": attempt,
                    "passed": grade["passed"],
                    "api_error": grade["api_error"],
                    "failed_checks": grade["failed_checks"],
                })
            per_case[case.id] = {
                "id": case.id,
                "owner": case.owner,
                "category": case.category,
                "description": case.description,
                "passed": passed_k,
                "total": k,
                "api_errors": api_errors_k,
                "all_passed": passed_k == k,
                "attempts": attempt_summaries,
            }

    summary = {
        "mode": mode,
        "variant": variant,
        "k": k,
        "as_of": as_of_iso,
        "commit": commit,
        "cases_file": str(cases_path),
        "total_cases": len(cases),
        "total_runs": total_runs,
        "total_passed": total_passed,
        "total_api_errors": total_api_errors,
        "full_pass_cases": sum(1 for c in per_case.values() if c["all_passed"]),
        "cases": per_case,
    }
    (out_root / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chạy bộ Eval SAL (D3.1)")
    parser.add_argument("--cases", default="cases.json", help="Đường dẫn tới cases.json")
    parser.add_argument("--k", type=int, default=3, help="Số lần lặp mỗi ca (mặc định 3)")
    parser.add_argument("--mode", choices=("offline", "real"), default="offline")
    parser.add_argument("--variant", choices=("baseline", "after"), default="baseline")
    parser.add_argument("--out", required=True, help="Thư mục lưu kết quả (VD: runs/baseline)")
    args = parser.parse_args(argv)

    summary = run_eval_suite(
        cases_path=args.cases,
        k=args.k,
        mode=args.mode,
        variant=args.variant,
        out_dir=args.out,
    )
    print(
        f"Eval xong [{summary['variant']}/{summary['mode']}]: "
        f"{summary['total_passed']}/{summary['total_runs']} lượt đạt, "
        f"{summary['full_pass_cases']}/{summary['total_cases']} ca đạt {summary['k']}/{summary['k']}, "
        f"lỗi API: {summary['total_api_errors']}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
