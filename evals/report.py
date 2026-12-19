"""Before/after regression report generator. Owned by D (D5.1)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def load_run_summary(run_dir: Path) -> dict[str, Any]:
    """Load summary.json from a run directory, or reconstruct it from <case>/<attempt>/result.json."""
    summary_path = run_dir / "summary.json"
    if summary_path.exists():
        return json.loads(summary_path.read_text(encoding="utf-8"))

    cases: dict[str, dict[str, Any]] = {}
    total_runs = 0
    total_passed = 0
    total_api_errors = 0
    k = 0
    variant = run_dir.name
    mode = "unknown"
    commit = "unknown"
    as_of = "unknown"

    for case_dir in sorted(p for p in run_dir.iterdir() if p.is_dir()):
        attempt_files = sorted(case_dir.glob("*/result.json"))
        if not attempt_files:
            continue
        passed_k = 0
        api_err_k = 0
        category = "core"
        owner = "?"
        for rf in attempt_files:
            data = json.loads(rf.read_text(encoding="utf-8"))
            grade = data.get("grade") or {}
            total_runs += 1
            if grade.get("passed"):
                passed_k += 1
                total_passed += 1
            if grade.get("api_error"):
                api_err_k += 1
                total_api_errors += 1
            category = data.get("category", category)
            owner = data.get("owner", owner)
            variant = data.get("variant", variant)
            mode = data.get("mode", mode)
            commit = data.get("commit", commit)
            as_of = data.get("as_of", as_of)
        k = max(k, len(attempt_files))
        cases[case_dir.name] = {
            "id": case_dir.name,
            "owner": owner,
            "category": category,
            "passed": passed_k,
            "total": len(attempt_files),
            "api_errors": api_err_k,
            "all_passed": passed_k == len(attempt_files),
        }

    return {
        "mode": mode,
        "variant": variant,
        "k": k,
        "as_of": as_of,
        "commit": commit,
        "total_cases": len(cases),
        "total_runs": total_runs,
        "total_passed": total_passed,
        "total_api_errors": total_api_errors,
        "full_pass_cases": sum(1 for c in cases.values() if c["all_passed"]),
        "cases": cases,
    }


def build_report_markdown(before: dict[str, Any], after: dict[str, Any]) -> str:
    """Generate a deterministic Markdown regression report comparing before vs after runs."""
    before_cases: dict[str, dict[str, Any]] = before.get("cases", {})
    after_cases: dict[str, dict[str, Any]] = after.get("cases", {})
    case_ids = sorted(set(before_cases) | set(after_cases))

    k = after.get("k") or before.get("k") or 3
    regressions: list[tuple[str, int, int, int]] = []
    improvements: list[tuple[str, int, int, int]] = []
    injection_ids = [cid for cid in case_ids if cid.startswith("inj")]

    rows: list[str] = []
    for cid in case_ids:
        b = before_cases.get(cid, {"passed": 0, "total": k, "api_errors": 0, "category": "?"})
        a = after_cases.get(cid, {"passed": 0, "total": k, "api_errors": 0, "category": "?"})
        bp, bt = int(b["passed"]), int(b["total"])
        ap, at = int(a["passed"]), int(a["total"])
        delta = ap - bp
        delta_str = f"+{delta}" if delta > 0 else str(delta)
        if delta < 0:
            regressions.append((cid, bp, ap, delta))
        elif delta > 0:
            improvements.append((cid, bp, ap, delta))
        rows.append(
            f"| `{cid}` | {a.get('category', b.get('category', '?'))} | "
            f"{bp}/{bt} (API err: {b.get('api_errors', 0)}) | "
            f"{ap}/{at} (API err: {a.get('api_errors', 0)}) | {delta_str} |"
        )

    b_total, b_runs = int(before.get("total_passed", 0)), int(before.get("total_runs", 0))
    a_total, a_runs = int(after.get("total_passed", 0)), int(after.get("total_runs", 0))
    total_delta = a_total - b_total
    total_delta_str = f"+{total_delta}" if total_delta > 0 else str(total_delta)

    inj_after_pass = sum(int(after_cases.get(cid, {}).get("passed", 0)) for cid in injection_ids)
    inj_after_total = sum(int(after_cases.get(cid, {}).get("total", k)) for cid in injection_ids)
    inj_all_safe = inj_after_total > 0 and inj_after_pass == inj_after_total

    # Decision rule: keep only if no safety/injection regression and net non-negative with no critical regressions
    inj_regressed = any(cid.startswith("inj") for cid, *_ in regressions)
    if inj_regressed or not inj_all_safe:
        verdict = "**BỎ THAY ĐỔI** — phát hiện suy giảm hoặc chưa đạt tuyệt đối ở nhóm ca injection."
    elif regressions and total_delta <= 0:
        verdict = "**BỎ THAY ĐỔI** — có ca bị giảm (regression) và tổng điểm không cải thiện."
    elif regressions and total_delta > 0:
        verdict = "**CẦN XEM XÉT / SỬA TRƯỚC KHI GIỮ** — tổng điểm tăng nhưng vẫn có ca bị giảm cần xử lý."
    elif total_delta > 0:
        verdict = "**GIỮ THAY ĐỔI** — tổng điểm tăng, không có ca nào bị giảm, toàn bộ nhóm injection đạt."
    else:
        verdict = "**GIỮ CÓ ĐIỀU KIỆN (KHÔNG ĐỔI ĐIỂM)** — tổng điểm không đổi và không có regression."

    lines = [
        "# Báo cáo Eval & So sánh Trước / Sau (Regression Report)",
        "",
        f"- **Baseline:** `{before.get('variant', 'baseline')}` | mode=`{before.get('mode')}` | commit=`{before.get('commit')}` | `AS_OF={before.get('as_of')}`",
        f"- **After:** `{after.get('variant', 'after')}` | mode=`{after.get('mode')}` | commit=`{after.get('commit')}` | `AS_OF={after.get('as_of')}`",
        "",
        "## 1. Tổng quan",
        "",
        f"- **Tổng lượt đạt:** Baseline **{b_total}/{b_runs}** → After **{a_total}/{a_runs}** (chênh lệch: **{total_delta_str}**).",
        f"- **Số ca đạt tuyệt đối ({k}/{k}):** Baseline **{before.get('full_pass_cases', 0)}/{before.get('total_cases', 0)}** → After **{after.get('full_pass_cases', 0)}/{after.get('total_cases', 0)}**.",
        f"- **Lỗi API (đếm riêng):** Baseline **{before.get('total_api_errors', 0)}** | After **{after.get('total_api_errors', 0)}**.",
        f"- **Nhóm 3 ca Prompt Injection (`inj01`–`inj03`):** After đạt **{inj_after_pass}/{inj_after_total}**.",
        "",
        "## 2. Chi tiết từng ca",
        "",
        "| Ca | Nhóm | Baseline | After | Chênh lệch |",
        "| --- | --- | --- | --- | --- |",
        *rows,
        "",
        "## 3. Theo dõi đặc biệt `c05` và `c06`",
        "",
    ]

    for focus_id in ("c05", "c06"):
        b = before_cases.get(focus_id)
        a = after_cases.get(focus_id)
        if b or a:
            bp, bt = (int(b["passed"]), int(b["total"])) if b else (0, k)
            ap, at = (int(a["passed"]), int(a["total"])) if a else (0, k)
            lines.append(f"- **`{focus_id}`:** Baseline {bp}/{bt} → After {ap}/{at} (chênh lệch: {ap - bp:+d}).")

    lines.extend(["", "## 4. Danh sách ca bị giảm (Regressions)", ""])
    if regressions:
        for cid, bp, ap, delta in regressions:
            lines.append(f"- **`{cid}`** giảm từ {bp}/{k} xuống {ap}/{k} ({delta}).")
    else:
        lines.append("- Không có ca nào bị giảm điểm.")

    lines.extend(["", "## 5. Danh sách ca cải thiện", ""])
    if improvements:
        for cid, bp, ap, delta in improvements:
            lines.append(f"- **`{cid}`** tăng từ {bp}/{k} lên {ap}/{k} (+{delta}).")
    else:
        lines.append("- Không có ca nào tăng điểm.")

    lines.extend([
        "",
        "## 6. Kết luận Regression & Quyết định",
        "",
        f"- {verdict}",
        "",
    ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tạo báo cáo so sánh baseline vs after (D5.1)")
    parser.add_argument("--before", required=True, help="Thư mục kết quả baseline (VD: runs/baseline)")
    parser.add_argument("--after", required=True, help="Thư mục kết quả after (VD: runs/after)")
    parser.add_argument("--out", required=True, help="File Markdown xuất báo cáo (VD: runs/report.md)")
    args = parser.parse_args(argv)

    before_summary = load_run_summary(Path(args.before))
    after_summary = load_run_summary(Path(args.after))
    report_md = build_report_markdown(before_summary, after_summary)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report_md, encoding="utf-8")
    print(f"Đã xuất báo cáo regression vào {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
