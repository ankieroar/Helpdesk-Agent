"""Markdown policy loader producing Document chunks from knowledge/. Owned by C (C2.1)."""

from pathlib import Path
from typing import Any


def load_documents(knowledge_dir: Path) -> list[Any]:
    raise NotImplementedError("C2.1: implement Markdown chunk loader in helpdesk/rag/loader.py")
