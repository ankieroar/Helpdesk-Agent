"""Post-draft policy accuracy reviewer. Owned by C (C5.1)."""

from .contracts import Chunk, ReviewVerdict


def review(draft: str, chunks: list[Chunk]) -> ReviewVerdict:
    raise NotImplementedError("C5.1: implement review in helpdesk/reviewer.py")
