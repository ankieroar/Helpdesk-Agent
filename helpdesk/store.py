"""SQLite demo store for tickets, ledger, and mutable stock. Owned by B (B1.3)."""

from pathlib import Path


def reset_demo_db(db_path: Path) -> None:
    """Initialize a fresh SQLite database from read-only JSON fixtures."""
    raise NotImplementedError("B1.3: implement reset_demo_db in helpdesk/store.py")
