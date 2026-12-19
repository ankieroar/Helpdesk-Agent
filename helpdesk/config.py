"""Shared runtime configuration and filesystem paths for SAL."""

from datetime import date
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT_DIR / "data"
KNOWLEDGE_DIR = ROOT_DIR / "knowledge"
SKILLS_DIR = ROOT_DIR / "skills"
VAR_DIR = ROOT_DIR / "var"
RUNS_DIR = ROOT_DIR / "runs"
DEFAULT_AS_OF = date(2026, 12, 15)


def load_env() -> None:
    """Load local .env without overriding already-set process env vars."""
    load_dotenv(ROOT_DIR / ".env", override=False)


def get_as_of() -> date:
    """Return fixed reference date for deterministic demo and eval runs."""
    load_env()
    raw = os.getenv("SAL_AS_OF", "").strip()
    return date.fromisoformat(raw) if raw else DEFAULT_AS_OF


def get_staff_token() -> str:
    """Return the server-side staff token configured in environment or .env."""
    load_env()
    return os.getenv("STAFF_TOKEN", "").strip()


def use_mcp() -> bool:
    """Return True when MCP transport is enabled for order lookups."""
    load_env()
    return os.getenv("SAL_USE_MCP", "").strip().lower() in {"1", "true", "yes"}


AS_OF = DEFAULT_AS_OF
