"""Programmatic [doc#n] citation verifier. Owned by C (C2.3)."""

from ..contracts import Chunk, CitationReport


def check_citations(answer: str, chunks: list[Chunk]) -> CitationReport:
    raise NotImplementedError("C2.3: implement check_citations in helpdesk/rag/citations.py")
