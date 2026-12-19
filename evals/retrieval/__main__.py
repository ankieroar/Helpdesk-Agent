"""Recall@3 evaluation on the 8-question golden set. Owned by C (C3.3)."""

import argparse
import json
from pathlib import Path

from helpdesk.config import ROOT_DIR
from helpdesk.rag.retriever import search_policy


def evaluate(golden_path: Path, k: int = 3) -> list[dict[str, object]]:
    """Run the retriever on each golden question and return per-case results."""
    cases = json.loads(golden_path.read_text(encoding="utf-8"))
    results: list[dict[str, object]] = []
    for case in cases:
        expected = list(case["expected_ids"])
        retrieved = [chunk.id for chunk in search_policy(case["question"], k)]
        hit_count = sum(1 for cid in expected if cid in retrieved)
        results.append(
            {
                "id": case["id"],
                "topic": case.get("topic", ""),
                "question": case["question"],
                "expected_ids": expected,
                "retrieved_ids": retrieved,
                "hits": hit_count,
                "recall": hit_count / len(expected) if expected else 0.0,
            }
        )
    return results


def mean_recall(results: list[dict[str, object]]) -> float:
    if not results:
        return 0.0
    return sum(float(case["recall"]) for case in results) / len(results)


def build_report(results: list[dict[str, object]], k: int, recall: float, golden_path: Path) -> str:
    lines = [
        f"# Recall@{k} — bộ câu hỏi chuẩn",
        "",
        f"- Golden: `{golden_path.resolve().relative_to(ROOT_DIR).as_posix()}`",
        f"- Số câu: {len(results)}",
        f"- Recall@{k} trung bình: **{recall:.3f}**",
        "",
        f"| Câu | Chủ đề | Top {k} | Kỳ vọng | Recall |",
        "| --- | --- | --- | --- | --- |",
    ]
    for case in results:
        topic = str(case["topic"]).replace("|", "/")
        retrieved = ", ".join(f"`{cid}`" for cid in case["retrieved_ids"]) or "không có"
        expected = ", ".join(f"`{cid}`" for cid in case["expected_ids"])
        lines.append(
            f"| {case['id']} | {topic} | {retrieved} | {expected} | {float(case['recall']):.2f} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tính Recall@k của RAG trên bộ câu hỏi chuẩn")
    parser.add_argument(
        "--golden",
        default="evals/retrieval/golden.json",
        help="Đường dẫn file JSON gồm câu hỏi và danh sách ID đoạn kỳ vọng.",
    )
    parser.add_argument(
        "--out",
        default="runs/retrieval",
        help="Thư mục ghi results.json và report.md.",
    )
    parser.add_argument("--k", type=int, default=3, help="Số đoạn lấy trong top k (mặc định 3).")
    args = parser.parse_args(argv)
    if args.k < 1:
        parser.error("--k phải ít nhất là 1.")

    golden_path = Path(args.golden)
    if not golden_path.is_absolute():
        golden_path = ROOT_DIR / golden_path
    if not golden_path.is_file():
        parser.error(f"Không tìm thấy file golden: {golden_path}")

    results = evaluate(golden_path, args.k)
    recall = mean_recall(results)

    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT_DIR / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        golden_label = golden_path.resolve().relative_to(ROOT_DIR).as_posix()
    except ValueError:
        golden_label = golden_path.as_posix()
    payload = {"golden": golden_label, "k": args.k, "recall_at_k": round(recall, 4), "cases": results}
    (out_dir / "results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    report = build_report(results, args.k, recall, golden_path)
    (out_dir / "report.md").write_text(report, encoding="utf-8")

    print(f"Recall@{args.k} = {recall:.3f} ({len(results)} câu)")
    print(f"Đã ghi {out_dir / 'results.json'} và {out_dir / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

