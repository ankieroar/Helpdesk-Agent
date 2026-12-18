"""Per-customer long-term SQLite memory. Owned by D (D1.2)."""

from .contracts import Fact


def remember(customer_id: str, fact: str, source: str) -> Fact:
    """Store a customer fact with source session and date."""
    raise NotImplementedError("D1.2: implement remember in helpdesk/memory.py")


def recall(customer_id: str, query: str, k: int = 3) -> list[Fact]:
    """Retrieve up to k relevant facts isolated to customer_id."""
    raise NotImplementedError("D1.2: implement recall in helpdesk/memory.py")


def extract_facts(text: str) -> list[str]:
    """Extract relevant customer preference facts from a message."""
    raise NotImplementedError("D1.2: implement extract_facts in helpdesk/memory.py")
