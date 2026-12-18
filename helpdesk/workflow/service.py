"""Approval workflow service API. Owned by B (B3.2)."""

from typing import Literal

from ..contracts import ActorRole, Proposal, TicketView


def start(proposal: Proposal, ticket_id: str) -> TicketView:
    raise NotImplementedError("B3.2: implement start in helpdesk/workflow/service.py")


def list_pending() -> list[TicketView]:
    raise NotImplementedError("B3.2: implement list_pending in helpdesk/workflow/service.py")


def decide(ticket_id: str, decision: Literal["approve", "reject"], staff: str, note: str = "") -> TicketView:
    raise NotImplementedError("B3.2: implement decide in helpdesk/workflow/service.py")


def get_ticket(ticket_id: str, actor_id: str, role: ActorRole = "customer") -> TicketView | None:
    raise NotImplementedError("B3.2: implement get_ticket in helpdesk/workflow/service.py")


def reply(ticket_id: str, text: str, staff: str) -> TicketView:
    raise NotImplementedError("B3.2: implement reply in helpdesk/workflow/service.py")
