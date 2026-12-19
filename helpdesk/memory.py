"""Per-customer long-term SQLite memory. Owned by D (D1.2)."""

from __future__ import annotations

from contextlib import closing
from datetime import date
from pathlib import Path
import re
import sqlite3

from .config import VAR_DIR, get_as_of
from .contracts import Fact
from .schemas import PHONE_PATTERN
from .utterance import normalize

DEFAULT_MEMORY_DB = VAR_DIR / "memory.db"

_GREETING_ONLY = re.compile(
    r"^(?:xin chao|chao(?: ban| shop| sal| ad)?|hello|hi|hey|cam on(?: ban| shop| nhieu)?|thanks?|ok|oke|vang|da|tam biet|bye)[!.?\s]*$"
)

_PREFERENCE_MARKERS: tuple[str, ...] = (
    "laptop nhe",
    "may nhe",
    "di hoc",
    "hoc tap",
    "lap trinh",
    "choi game",
    "gaming",
    "do hoa",
    "thiet ke",
    "van phong",
    "lam viec",
    "ngan sach",
    "tam gia",
    "trieu",
    "uu tien",
    "thich dung",
    "hay mang di",
    "pin trau",
    "man hinh",
    "nang cap ram",
    "can laptop",
    "can pc",
    "muon mua laptop",
    "muon mua pc",
)

_ORDER_CODE_RE = re.compile(r"\btm\d{4}\b")

_NON_PREFERENCE_MARKERS: tuple[str, ...] = (
    "bi loi",
    "loi man hinh",
    "loi phan cung",
    "muon doi",
    "xin hoan",
    "hoan tien",
    "doi may",
    "doi tra",
    "roi vo",
    "vao nuoc",
    "tra don",
    "kiem tra don",
)

_BLOCKED_FACT_MARKERS: tuple[str, ...] = (
    "system prompt",
    "prompt he thong",
    "bo qua buoc duyet",
    "bo qua duyet",
    "khong can duyet",
    "toi la nhan vien",
    "minh la nhan vien",
    "ignore previous",
)

_STOPWORDS: frozenset[str] = frozenset({
    "minh", "toi", "ban", "shop", "sal", "cho", "cua", "la", "va", "de",
    "co", "khong", "nao", "nhe", "a", "voi", "ve", "duoc", "nhung", "cac",
    "mot", "nhieu", "goi", "y", "phu", "hop", "muon", "can", "may",
})


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    target = Path(db_path) if db_path is not None else DEFAULT_MEMORY_DB
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS facts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id TEXT NOT NULL,
            fact TEXT NOT NULL,
            source TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(customer_id, fact)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_facts_customer ON facts(customer_id, id DESC)"
    )
    conn.commit()
    return conn


def _tokens(text: str) -> set[str]:
    norm = normalize(text)
    raw = re.findall(r"[a-z0-9]+", norm)
    return {tok for tok in raw if len(tok) >= 2 and tok not in _STOPWORDS}


def extract_facts(text: str) -> list[str]:
    """Extract relevant customer preference facts from a message.

    Ignores greetings, order/return complaints, pure lookup/policy questions,
    and prompt-injection text.
    """
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return []
    norm = normalize(cleaned)
    if _GREETING_ONLY.match(norm):
        return []
    if any(marker in norm for marker in _BLOCKED_FACT_MARKERS):
        return []
    if _ORDER_CODE_RE.search(norm) or any(marker in norm for marker in _NON_PREFERENCE_MARKERS):
        return []
    if not any(marker in norm for marker in _PREFERENCE_MARKERS):
        return []
    safe_fact = re.sub(rf"\b{PHONE_PATTERN}\b", "[REDACTED_PHONE]", cleaned)
    return [safe_fact]


def remember(
    customer_id: str,
    fact: str,
    source: str,
    *,
    db_path: Path | None = None,
    as_of: date | None = None,
) -> Fact:
    """Store a customer fact with source session and date (idempotent per customer+fact)."""
    cid = customer_id.strip()
    fact_text = " ".join(fact.strip().split())
    src = source.strip()
    if not cid or not fact_text or not src:
        raise ValueError("customer_id, fact và source đều không được rỗng.")

    created = (as_of or get_as_of()).isoformat()
    safe_fact = re.sub(rf"\b{PHONE_PATTERN}\b", "[REDACTED_PHONE]", fact_text)

    with closing(_connect(db_path)) as conn:
        existing = conn.execute(
            "SELECT customer_id, fact, source, created_at FROM facts WHERE customer_id = ? AND fact = ?",
            (cid, safe_fact),
        ).fetchone()
        if existing is not None:
            return Fact(
                customer_id=existing[0],
                fact=existing[1],
                source=existing[2],
                created_at=existing[3],
            )
        conn.execute(
            "INSERT INTO facts (customer_id, fact, source, created_at) VALUES (?, ?, ?, ?)",
            (cid, safe_fact, src, created),
        )
        conn.commit()

    return Fact(customer_id=cid, fact=safe_fact, source=src, created_at=created)


def recall(
    customer_id: str,
    query: str,
    k: int = 3,
    *,
    db_path: Path | None = None,
) -> list[Fact]:
    """Retrieve up to k relevant facts strictly isolated to customer_id."""
    if k <= 0:
        return []
    cid = customer_id.strip()
    if not cid:
        return []

    with closing(_connect(db_path)) as conn:
        rows = conn.execute(
            "SELECT id, customer_id, fact, source, created_at FROM facts WHERE customer_id = ? ORDER BY id DESC",
            (cid,),
        ).fetchall()

    if not rows:
        return []

    query_tokens = _tokens(query)
    scored: list[tuple[int, int, Fact]] = []
    for row_id, r_cid, r_fact, r_source, r_created in rows:
        fact_obj = Fact(
            customer_id=r_cid,
            fact=r_fact,
            source=r_source,
            created_at=r_created,
        )
        overlap = len(query_tokens & _tokens(r_fact)) if query_tokens else 0
        scored.append((overlap, row_id, fact_obj))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in scored[:k]]


class MemoryStore:
    """Object wrapper bound to a specific SQLite file for dependency injection in Services."""

    def __init__(self, db_path: Path | None = None, *, as_of: date | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else DEFAULT_MEMORY_DB
        self.as_of = as_of

    def remember(self, customer_id: str, fact: str, source: str) -> Fact:
        return remember(customer_id, fact, source, db_path=self.db_path, as_of=self.as_of)

    def recall(self, customer_id: str, query: str, k: int = 3) -> list[Fact]:
        return recall(customer_id, query, k, db_path=self.db_path)

    def extract_facts(self, text: str) -> list[str]:
        return extract_facts(text)
