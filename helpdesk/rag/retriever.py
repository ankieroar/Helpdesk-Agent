"""LangChain Core BaseRetriever wrapping BM25 for policy search. Owned by C (C2.2)."""

from functools import lru_cache
import re
from typing import Any

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import Field
from rank_bm25 import BM25Okapi

from ..config import KNOWLEDGE_DIR
from ..contracts import Chunk
from ..utterance import normalize
from .loader import load_documents

_WORD = re.compile(r"[^\W_]+", re.UNICODE)

# Function words removed from queries before computing term coverage so that
# questions about a topic outside the corpus score near zero.
STOPWORDS = frozenset(
    {
        "a", "ban", "bang", "bi", "biet", "cac", "can", "cho", "chinh", "co", "cua", "da",
        "de", "den", "di", "do", "duoc", "gi", "hay", "hong", "khi", "khong", "la", "lai",
        "lam", "luc", "minh", "mot", "muon", "nao", "nay", "nhe", "nhu", "nhung", "nua", "o",
        "sach", "sao", "tai", "the", "theo", "thi", "toi", "trong", "tu", "va", "vay", "ve",
        "voi", "xin",
    }
)

# A chunk must contain at least this share of the question's meaningful words
# and reach MIN_SCORE (BM25 x coverage); otherwise the policy branch hands the
# question to staff instead of answering from unrelated matches.
MIN_COVERAGE = 0.35
MIN_SCORE = 2.0
BM25_K1 = 0.9
BM25_B = 0.75


def tokenize_plain(text: str) -> list[str]:
    """Accent-stripped word tokens used for coverage checks and the plain index."""
    return _WORD.findall(normalize(text.casefold()))


def _meaningful_words(text: str) -> set[str]:
    """Accent-stripped question words with Vietnamese function words removed."""
    words = [word for word in tokenize_plain(text) if word not in STOPWORDS]
    return set(words or tokenize_plain(text))


def tokenize(text: str) -> list[str]:
    """Word tokens indexed in both accented and accent-stripped forms without stopwords."""
    accented = [
        word for word in _WORD.findall(text.casefold()) if normalize(word) not in STOPWORDS
    ]
    plain = [word for word in tokenize_plain(text) if word not in STOPWORDS]
    return accented + plain


def _document_tokens(document: Document) -> list[str]:
    """Index both the (twice-repeated) section title and the section body."""
    title = str(document.metadata.get("title", ""))
    return tokenize(f"{title} {title} {document.page_content}")


def _document_word_set(document: Document) -> set[str]:
    title = str(document.metadata.get("title", ""))
    return {word for word in tokenize_plain(f"{title} {document.page_content}")}


class BM25Retriever(BaseRetriever):
    """Pydantic-friendly LangChain retriever over policy Documents using rank_bm25."""

    documents: list[Document] = Field(default_factory=list)
    k: int = 3
    min_coverage: float = MIN_COVERAGE
    min_score: float = MIN_SCORE
    bm25: Any = None

    def model_post_init(self, __context: Any) -> None:
        corpus = [_document_tokens(document) for document in self.documents]
        self.bm25 = (
            BM25Okapi(corpus, k1=BM25_K1, b=BM25_B) if corpus and any(corpus) else None
        )

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        if self.bm25 is None or self.k <= 0:
            return []
        tokens = tokenize(query)
        if not tokens:
            return []
        query_words = _meaningful_words(query)
        scores = self.bm25.get_scores(tokens)
        ranked = []
        for position, (score, document) in enumerate(zip(scores, self.documents, strict=True)):
            if score <= 0:
                continue
            coverage = (
                len(query_words & _document_word_set(document)) / len(query_words)
                if query_words
                else 1.0
            )
            if coverage < self.min_coverage:
                continue
            combined = float(score) * coverage
            if combined < self.min_score:
                continue
            ranked.append(
                (
                    combined,
                    str(document.metadata.get("id", "")),
                    position,
                )
            )
        ranked.sort(key=lambda item: (-item[0], item[1], item[2]))
        return [self.documents[position] for _score, _chunk_id, position in ranked][: self.k]


@lru_cache(maxsize=1)
def default_retriever() -> BM25Retriever:
    """Build (once) the BM25 retriever over the knowledge/ policy corpus."""
    return BM25Retriever(documents=load_documents(KNOWLEDGE_DIR))


def document_to_chunk(document: Document) -> Chunk:
    metadata = document.metadata
    return Chunk(
        id=str(metadata["id"]),
        title=str(metadata["title"]),
        text=document.page_content,
        source=str(metadata.get("source", "")),
    )


def search_policy(query: str, k: int = 3) -> list[Chunk]:
    """Return up to k policy chunks most relevant to query (empty when unrelated)."""
    if k <= 0:
        return []
    retriever = default_retriever()
    if retriever.k != k:
        retriever = retriever.model_copy(update={"k": k})
    return [document_to_chunk(document) for document in retriever.invoke(query)]
