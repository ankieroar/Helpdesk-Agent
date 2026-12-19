"""Fallback CLI for SAL approval workflow (B3.3).

Usage:
    python -m helpdesk.workflow list
    python -m helpdesk.workflow approve T001 --staff NV01
    python -m helpdesk.workflow reject T001 --staff NV01 --note "Thiếu bằng chứng"
    python -m helpdesk.workflow reply T002 "Đã kiểm tra" --staff NV01
    python -m helpdesk.workflow show T001 --actor KH003 --role customer
"""

from __future__ import annotations

import argparse
import importlib
import json
import os

from ..store import DEFAULT_DB_PATH
from .service import make_default_service


def _load_service(db_path: str | None, checkpoint_db: str | None):
    factory_path = os.getenv("HELPDESK_WORKFLOW_FACTORY", "").strip()
    if factory_path:
        module_name, function_name = factory_path.split(":", 1)
        module = importlib.import_module(module_name)
        return getattr(module, function_name)()
    return make_default_service(
        db_path or os.getenv("HELPDESK_DB", str(DEFAULT_DB_PATH)),
        checkpoint_db or os.getenv("HELPDESK_CHECKPOINT_DB"),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="SAL approval workflow CLI")
    parser.add_argument("--db", default=None, help="Đường dẫn SQLite demo DB")
    parser.add_argument("--checkpoint-db", default=None, help="Đường dẫn SQLite checkpointer DB")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="Liệt kê các ticket đang chờ duyệt / cần hỗ trợ")

    for name in ("approve", "reject"):
        p = sub.add_parser(name, help=f"{'Duyệt' if name == 'approve' else 'Từ chối'} ticket")
        p.add_argument("ticket_id")
        p.add_argument("--staff", default="staff-cli", help="Mã/tên nhân viên duyệt")
        p.add_argument("--note", default="", help="Ghi chú quyết định")

    p_reply = sub.add_parser("reply", help="Phản hồi hỗ trợ (không duyệt giao dịch)")
    p_reply.add_argument("ticket_id")
    p_reply.add_argument("text")
    p_reply.add_argument("--staff", default="staff-cli", help="Mã/tên nhân viên trả lời")

    p_show = sub.add_parser("show", help="Xem trạng thái 1 ticket")
    p_show.add_argument("ticket_id")
    p_show.add_argument("--actor", required=True, help="Mã khách hoặc nhân viên")
    p_show.add_argument("--role", choices=("customer", "staff"), default="customer")

    args = parser.parse_args()
    service = _load_service(args.db, args.checkpoint_db)

    if args.command == "list":
        result = service.list_pending()
    elif args.command in {"approve", "reject"}:
        result = service.decide(args.ticket_id, args.command, args.staff, note=args.note)
    elif args.command == "reply":
        result = service.reply(args.ticket_id, args.text, args.staff)
    else:
        result = service.get_ticket(args.ticket_id, args.actor, role=args.role)

    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
