"""Markdown policy loader producing Document chunks from knowledge/. Owned by C (C2.1)."""

import re
from pathlib import Path

from langchain_core.documents import Document

from ..config import DATA_DIR, ROOT_DIR

_H1 = re.compile(r"^#\s+(.+?)\s*$")
_H2 = re.compile(r"^##\s+(.+?)\s*$")
_FENCE = re.compile(r"^\s*```")


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _source_label(path: Path, knowledge_root: Path) -> str:
    resolved = path.resolve()
    if _is_within(resolved, ROOT_DIR):
        return resolved.relative_to(ROOT_DIR).as_posix()
    relative = resolved.relative_to(knowledge_root).as_posix()
    return f"{knowledge_root.name}/{relative}"


def _parse_sections(text: str, fallback_title: str) -> list[tuple[str, str]]:
    """Split Markdown into (title, body) pairs using `## ` headings.

    A leading `# ` heading becomes the title for files without sections.
    Heading-like lines inside fenced code blocks are kept as plain text.
    """
    sections: list[tuple[str, str]] = []
    title = fallback_title
    body: list[str] = []
    in_fence = False

    def flush() -> None:
        content = "\n".join(body).strip()
        if content:
            sections.append((title, content))
        body.clear()

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if _FENCE.match(line):
            in_fence = not in_fence
            body.append(line)
            continue
        if not in_fence:
            heading2 = _H2.match(line)
            if heading2:
                flush()
                title = heading2.group(1).strip()
                continue
            heading1 = _H1.match(line)
            if heading1 and not sections and not "\n".join(body).strip():
                title = heading1.group(1).strip()
                continue
        body.append(line)
    flush()
    return sections


def load_documents(knowledge_dir: Path) -> list[Document]:
    """Load Markdown sections under knowledge_dir as LangChain Document chunks.

    Every chunk carries metadata {id, title, source} where id is `<file>#<n>`
    (n is the 1-based section order inside the file). Only Markdown files inside
    knowledge_dir are read; data/ is refused because order and stock state must
    only be served through tools.
    """
    root = Path(knowledge_dir).resolve()
    data_root = DATA_DIR.resolve()
    if _is_within(root, data_root) or _is_within(data_root, root):
        raise ValueError("RAG loader chỉ được đọc knowledge/, không nạp data/.")
    if not root.is_dir():
        raise FileNotFoundError(f"Không tìm thấy thư mục knowledge: {root}")

    documents: list[Document] = []
    for path in sorted(root.rglob("*.md")):
        relative = path.relative_to(root)
        if any(part.startswith(".") for part in relative.parts):
            continue
        resolved = path.resolve()
        if not _is_within(resolved, root) or _is_within(resolved, data_root):
            continue
        text = resolved.read_text(encoding="utf-8-sig")
        source = _source_label(path, root)
        for position, (title, content) in enumerate(_parse_sections(text, path.stem), start=1):
            documents.append(
                Document(
                    page_content=content,
                    metadata={
                        "id": f"{path.stem}#{position}",
                        "title": title,
                        "source": source,
                    },
                )
            )
    return documents
