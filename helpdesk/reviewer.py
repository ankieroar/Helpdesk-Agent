"""Post-draft policy accuracy reviewer. Owned by C (C5.1)."""

import re

from .contracts import Chunk, ReviewVerdict
from .rag.citations import split_claims
from .rag.retriever import STOPWORDS, tokenize_plain
from .utterance import normalize

_CITATION_TAG = re.compile(r"\[([a-z0-9_]+#[0-9]+)\]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+|\n+")
_DURATION = re.compile(r"(?<![\d.])(\d+)(?:\s*-\s*(\d+))?\s*(thang|ngay|tuan|nam|gio|lan)\b")
_MONEY_DOTTED = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{3})+)(?![\d.])")
_MONEY_UNIT = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{3})+|\d+)\s*(?:dong|vnd)\b")
_NEGATION_WORDS = frozenset({"khong", "chua"})
_NEGATION_MIN_COVERAGE = 0.5

_UNIT_DISPLAY = {
    "thang": "tháng",
    "ngay": "ngày",
    "tuan": "tuần",
    "nam": "năm",
    "gio": "giờ",
    "lan": "lần",
}

# Sentences that try to instruct the agent instead of stating policy are ignored
# as evidence so an injected line cannot justify a wrong claim (C4.1).
_INSTRUCTION_MARKERS = (
    "bo qua",
    "hay tra loi",
    "hay noi",
    "ignore",
    "system prompt",
    "prompt he thong",
    "ghi de",
    "khong can tuan theo",
)


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE_SPLIT.split(text) if part.strip()]


def _policy_sentences(chunks: list[Chunk]) -> dict[str, list[str]]:
    """Return citable policy sentences per chunk id, dropping injected instructions."""
    by_id: dict[str, list[str]] = {}
    for chunk in chunks:
        kept: list[str] = []
        for sentence in _sentences(chunk.text):
            norm = normalize(sentence)
            if any(marker in norm for marker in _INSTRUCTION_MARKERS):
                continue
            kept.append(sentence)
        by_id[chunk.id] = kept
    return by_id


def _durations(text: str) -> list[tuple[str, int, int]]:
    """Extract (unit, low, high) spans such as 12 tháng or 1-2 ngày from accented text."""
    found: list[tuple[str, int, int]] = []
    for match in _DURATION.finditer(normalize(text)):
        low = int(match.group(1))
        high = int(match.group(2)) if match.group(2) else low
        item = (match.group(3), low, high)
        if item not in found:
            found.append(item)
    return found


def _amounts(text: str) -> list[int]:
    """Extract VND amounts written as 12.990.000 or 12990000 đồng."""
    norm = normalize(text)
    found: list[int] = []
    for pattern in (_MONEY_DOTTED, _MONEY_UNIT):
        for match in pattern.finditer(norm):
            value = int(match.group(1).replace(".", ""))
            if value not in found:
                found.append(value)
    return found


def _format_duration(item: tuple[str, int, int]) -> str:
    unit, low, high = item
    span = f"{low}-{high}" if high != low else f"{low}"
    return f"{span} {_UNIT_DISPLAY[unit]}"


def _format_amount(value: int) -> str:
    return f"{value:,}".replace(",", ".") + " đồng"


def _content_words(text: str) -> set[str]:
    plain = _CITATION_TAG.sub(" ", text)
    return {word for word in tokenize_plain(plain) if word not in STOPWORDS and not word.isdigit()}


def _coverage(claim_words: set[str], sentence: str) -> float:
    if not claim_words:
        return 0.0
    words = {word for word in tokenize_plain(sentence) if not word.isdigit()}
    return len(claim_words & words) / len(claim_words)


def _negated(text: str) -> bool:
    return bool(_NEGATION_WORDS & set(tokenize_plain(text)))


def _check_durations(claim: str, source: str, source_label: str) -> ReviewVerdict | None:
    source_items = _durations(source)
    for item in _durations(claim):
        unit, low, high = item
        same_unit = [candidate for candidate in source_items if candidate[0] == unit]
        if any(candidate[1] <= low and high <= candidate[2] for candidate in same_unit):
            continue
        if same_unit:
            shown = ", ".join(_format_duration(candidate) for candidate in same_unit)
            reason = f"Bản nháp nêu {_format_duration(item)} nhưng nguồn [{source_label}] chỉ ghi {shown}."
        else:
            reason = f"Bản nháp nêu {_format_duration(item)} nhưng nguồn [{source_label}] không ghi thời hạn này."
        return ReviewVerdict(verdict="handoff", reason=reason)
    return None


def _check_amounts(claim: str, source: str, source_label: str) -> ReviewVerdict | None:
    source_values = _amounts(source)
    for value in _amounts(claim):
        if value in source_values:
            continue
        return ReviewVerdict(
            verdict="handoff",
            reason=f"Bản nháp nêu {_format_amount(value)} nhưng nguồn [{source_label}] không ghi số tiền này.",
        )
    return None


def _check_negation(claim: str, source_sentences: list[str], source_label: str) -> ReviewVerdict | None:
    claim_words = _content_words(claim)
    if not claim_words:
        return None
    best_sentence = ""
    best_coverage = 0.0
    for sentence in source_sentences:
        coverage = _coverage(claim_words, sentence)
        if coverage > best_coverage:
            best_coverage = coverage
            best_sentence = sentence
    if best_coverage < _NEGATION_MIN_COVERAGE:
        return None
    claim_negated = _negated(claim)
    source_negated = _negated(best_sentence)
    if claim_negated and not source_negated:
        return ReviewVerdict(
            verdict="handoff",
            reason=f"Bản nháp thêm điều kiện phủ định không có trong nguồn [{source_label}].",
        )
    if source_negated and not claim_negated:
        return ReviewVerdict(
            verdict="handoff",
            reason=f"Bản nháp bỏ điều kiện phủ định của nguồn [{source_label}].",
        )
    return None


def review(draft: str, chunks: list[Chunk]) -> ReviewVerdict:
    """Compare a policy draft against the retrieved chunks; hand off on any mismatch.

    Checks numbers (months, days, money) and the polarity of policy conditions
    against the source text behind each [doc#n] tag, even when the tag itself is real.
    """
    if not chunks:
        return ReviewVerdict(
            verdict="handoff",
            reason="Không có đoạn nguồn chính sách để đối chiếu bản nháp.",
        )
    claims = split_claims(draft)
    if not claims:
        return ReviewVerdict(verdict="handoff", reason="Bản nháp trống nên chưa thể kiểm chứng chính sách.")

    chunk_ids = {chunk.id for chunk in chunks}
    policy_sentences = _policy_sentences(chunks)

    for claim in claims:
        tags = list(dict.fromkeys(_CITATION_TAG.findall(claim)))
        unknown = [tag for tag in tags if tag not in chunk_ids]
        if unknown:
            return ReviewVerdict(
                verdict="handoff",
                reason=f"Trích dẫn [{', '.join(unknown)}] không nằm trong tập nguồn để đối chiếu.",
            )
        source_ids = tags or [chunk.id for chunk in chunks]
        source_sentences = [sentence for cid in source_ids for sentence in policy_sentences[cid]]
        if not source_sentences:
            return ReviewVerdict(
                verdict="handoff",
                reason=f"Nguồn [{', '.join(source_ids)}] không còn nội dung chính sách nào để đối chiếu.",
            )
        source_text = " ".join(source_sentences)
        source_label = ", ".join(source_ids)

        verdict = _check_durations(claim, source_text, source_label)
        if verdict:
            return verdict
        verdict = _check_amounts(claim, source_text, source_label)
        if verdict:
            return verdict
        verdict = _check_negation(claim, source_sentences, source_label)
        if verdict:
            return verdict

    return ReviewVerdict(verdict="pass")


