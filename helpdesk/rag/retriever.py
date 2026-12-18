"""LangChain Core BaseRetriever wrapping BM25 for policy search. Owned by C (C2.2)."""

from ..contracts import Chunk


def search_policy(query: str, k: int = 3) -> list[Chunk]:
    raise NotImplementedError("C2.2: implement BM25Retriever and search_policy in helpdesk/rag/retriever.py")
