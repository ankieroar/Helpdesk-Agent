"""Database state checks for c02, c06, and c07. Owned by B (B4.2)."""

from pathlib import Path


def check_db_state(db_path: Path, case_id: str) -> dict[str, object]:
    raise NotImplementedError("B4.2: implement DB state checks in evals/db_checks.py")
