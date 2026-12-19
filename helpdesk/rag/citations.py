"""Programmatic [doc#n] citation verifier. Owned by C (C2.3)."""

import re

from ..contracts import Chunk, CitationReport

_CITATION_TAG = re.compile(r"\[([a-z0-9_]+#[0-9]+)\]")
_CLAIM_SPLIT = re.compile(r"(?<=[.!?;])\s+")
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_CLAIM_MARKERS = " -*\t"
MISSING_CITATION_MESSAGE = "Câu trả lời chính sách chưa có trích dẫn [doc#n]."


def split_claims(answer: str) -> list[str]:
    """Split an answer into policy claims by line and sentence punctuation.

    Decimal dots such as `12.990.000` stay inside one claim because the split
    only happens when whitespace follows the punctuation mark. A trailing tag
    such as `"... đủ điều kiện. [warranty#1]"` belongs to the preceding claim
    instead of being counted as a claim without words of its own.
    """
    claims: list[str] = []
    for line in answer.splitlines():
        for part in _CLAIM_SPLIT.split(line):
            claim = part.strip(_CLAIM_MARKERS + " ")
            if not claim:
                continue
            tag_only = not _WORD.search(_CITATION_TAG.sub("", claim))
            if tag_only and claims:
                claims[-1] = f"{claims[-1]} {claim}"
                continue
            claims.append(claim)
    return claims


def check_citations(answer: str, chunks: list[Chunk]) -> CitationReport:
    """Verify every policy claim carries a [doc#n] tag from the retrieved top chunks."""
    allowed_ids = {chunk.id for chunk in chunks}
    found_ids = _CITATION_TAG.findall(answer)
    invalid_ids = list(dict.fromkeys(cid for cid in found_ids if cid not in allowed_ids))

    claims = split_claims(answer)
    missing = [claim for claim in claims if not _CITATION_TAG.search(claim)]
    if not claims:
        missing = [MISSING_CITATION_MESSAGE]

    ok = bool(found_ids) and not missing and not invalid_ids
    return CitationReport(ok=ok, missing=missing, invalid_ids=invalid_ids)
