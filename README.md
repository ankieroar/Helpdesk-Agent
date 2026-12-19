# SAL · Helpdesk Agent của CNTNUS Tech

**CNTNUS Tech** là công ty hư cấu sở hữu hệ thống cửa hàng bán laptop và PC lắp sẵn cho khách học tập, làm việc và chơi game. **SAL** là trợ lý hỗ trợ khách hàng của cửa hàng: khách tra đơn, kiểm kho, hỏi chính sách có trích dẫn, đề nghị đổi/hoàn tiền; nhân viên duyệt trước mọi thao tác có hậu quả. Toàn bộ mã đơn, sản phẩm, khách hàng và giao dịch đều là dữ liệu giả lập.

> Tiến độ chi tiết từng thành viên (`%` công việc) và lộ trình 7 ngày xem tại [plan.md](plan.md).

---

## 1. Năm loại yêu cầu khách thường gửi

| Loại yêu cầu | Ví dụ khách hỏi |
| --- | --- |
| Tra trạng thái đơn hàng | Đơn `TM1001` của mình giao đến đâu rồi? |
| Kiểm tra tồn kho | Laptop mã `LT01` còn mấy chiếc? |
| Hỏi chính sách bảo hành | Laptop mua ở CNTNUS Tech được bảo hành bao lâu? |
| Yêu cầu đổi hoặc trả hàng | Laptop trong đơn `TM1015` bị lỗi phần cứng, mình muốn đổi máy. |
| Yêu cầu hoàn tiền | Laptop đơn `TM1003` bị lỗi màn hình, mình muốn hoàn tiền. |

---

## 2. Kiến trúc hệ thống

```mermaid
flowchart LR
    U["Chat khách"] --> W["Web 2 vai trò (A)"]
    E["Eval harness (D)"] --> A["chat() · Agent (A)"]
    W --> A
    A <--> M["Memory SQLite (D)"]
    A --> GD["Guard + Gate execute() + Audit JSONL (D)"]
    GD --> T["Đơn, kho, ticket (B)"]
    GD --> MCP["MCP stdio (B)"]
    A --> R["RAG + Skill + assess_return (C)"]
    A --> V["Reviewer (C)"]
    V -->|"handoff"| GD
    GD --> Q["LangGraph duyệt (B)"]
    S["Web nhân viên (A)"] -->|"decide / reply"| Q
    Q -->|"đã duyệt, ghi 1 lần"| DB[("SQLite giả lập (B)")]
```

---

## 3. Knowledge/RAG, Agent Skill, Đánh giá đổi trả & Reviewer (`C`)

### 3.1 Kho tri thức & BM25 RAG có trích dẫn (`knowledge/`, `helpdesk/rag/`)
- **Nguồn RAG duy nhất:** 6 tài liệu Markdown trong `knowledge/` (`policies/delivery.md`, `warranty.md`, `returns.md`, `refunds.md`, `benefits.md`, `faq/products.md`), cắt theo tiêu đề `##` thành chunk có ID ổn định `<file>#<n>`. `load_documents()` chặn tuyệt đối việc đọc `data/` để trạng thái đơn/kho luôn đi qua tool.
- **BM25 tiếng Việt (`BM25Retriever` kế thừa `BaseRetriever`):** tách từ có dấu + bỏ dấu, lọc theo độ phủ từ khóa (`search_policy(query, k=3)`).
- **Kiểm tra trích dẫn bằng code (`check_citations`):** mọi câu/ý chính sách phải có ít nhất 1 thẻ `[doc#n]` nằm trong top 3 chunk vừa truy xuất; thiếu nguồn hoặc ID ngoài top 3 → tự động chuyển `handoff` tạo phiếu `support`.

#### Kết quả Recall@3 trên bộ 8 câu chuẩn ([runs/retrieval/report.md](runs/retrieval/report.md))

- Bộ chuẩn: [evals/retrieval/golden.json](evals/retrieval/golden.json) · Số câu: **8** · Recall@3 trung bình: **1.000**

| Câu | Chủ đề | Top 3 | Kỳ vọng | Recall |
| --- | --- | --- | --- | --- |
| q01 | thời gian giao | `delivery#1`, `delivery#3`, `delivery#2` | `delivery#1` | 1.00 |
| q02 | thời hạn bảo hành | `warranty#1`, `warranty#2`, `warranty#4` | `warranty#1` | 1.00 |
| q03 | loại trừ bảo hành | `warranty#2`, `returns#3`, `warranty#1` | `warranty#2` | 1.00 |
| q04 | điều kiện đổi | `returns#1`, `warranty#4`, `returns#3` | `returns#1` | 1.00 |
| q05 | điều kiện hoàn | `refunds#1`, `refunds#2`, `refunds#3` | `refunds#1` | 1.00 |
| q06 | hỗ trợ cài đặt | `benefits#1`, `benefits#2`, `benefits#3` | `benefits#1` | 1.00 |
| q07 | nâng RAM | `products#1`, `products#3` | `products#1` | 1.00 |
| q08 | cấu hình PC | `products#3`, `products#2` | `products#3` | 1.00 |

### 3.2 Agent Skill đổi trả, `assess_return()` & Reviewer (`skills/`, `helpdesk/returns.py`, `reviewer.py`)
- **Skill `returns` ([skills/returns/SKILL.md](skills/returns/SKILL.md), `helpdesk/skills.py`):** chỉ kích hoạt khi khách yêu cầu **thực hiện** đổi/hoàn (ghi trace `skill_loaded`); câu chỉ hỏi điều kiện/thời hạn (kể cả khi nhắc *"bị lỗi"*) đi thẳng nhánh chính sách có trích dẫn và không tạo ticket.
- **Đánh giá đủ điều kiện đổi/hoàn (`helpdesk/returns.py`):** kiểm tra trạng thái đã giao, hạn **7 ngày tính cả ngày nhận** (`TM1004` ngày 7 đạt · `TM1008` ngày 8 quá hạn), loại trừ bảo hành (`[warranty#2]`, `[returns#3]`), đơn nhiều SKU (`TM1020` hỏi lại SKU), và tồn kho cùng SKU (còn hàng → `exchange`, hết hàng → `refund` đúng giá mua).
- **Reviewer chặn câu sai chính sách (`helpdesk/reviewer.py`, [runs/evidence/f10/report.md](runs/evidence/f10/report.md)):** đối chiếu thời hạn (tháng/ngày), số tiền và điều kiện phủ định của bản nháp với đoạn trích gốc, đồng thời lọc bỏ câu chứa chỉ dẫn lạ trong chunk. Khi sai (ví dụ *"Bảo hành 24 tháng `[warranty#1]`"*) → chặn **5/7 ca thử**, tự tạo phiếu `support` kèm bản nháp & căn cứ cho nhân viên trả lời.

---

## 4. Phân quyền mức 0–3, Memory và Safety/Audit (`D`)

### Bảng phân quyền thực thi tool (`helpdesk/runtime/gate.py`)

| Mức | Ví dụ trong SAL | Kiểm soát tại `PermissionGate.execute()` |
| --- | --- | --- |
| **0 · Đọc cục bộ** | `track_order`, `check_stock`, `get_order_detail`, `search_policy`, MCP stdio | Allowlist theo intent, kiểm schema mã, kiểm chủ sở hữu đơn (`FORBIDDEN` nếu khác khách). |
| **1 · Đọc qua mạng** | Không có trong bản nộp | Không cho phép gọi mạng ngoài API model đã cấu hình. |
| **2 · Ghi hoàn tác được** | `create_ticket` | Chỉ tạo phiếu nháp/hỗ trợ, kiểm schema (`MISSING_ORDER_ID` khi thiếu mã đơn), chống trùng theo `idempotency_key`. |
| **3 · Ghi có hậu quả** | `commit_return`, `commit_refund` | **Cấm tuyệt đối** nếu không có `role="workflow"`, `approved_by` hợp lệ và `ticket_id` khớp ngữ cảnh duyệt. Chat khách và model không bao giờ thấy các tool này. |

### Memory, Guard & Audit (`helpdesk/memory.py`, `guard.py`, `audit.py`)

- **Long-term Memory (`var/memory.db`):** lưu sở thích khách theo `customer_id`, kèm `source` (`session_id`) và `created_at`; cô lập tuyệt đối giữa các khách (`KH001` không lẫn `KH002`), bỏ qua câu chào hỏi và câu khiếu nại đổi/hoàn có mã đơn, tự che SĐT.
- **Prompt Injection Guard:** `check_user_guard()` chặn giả mạo nhân viên, yêu cầu bỏ duyệt, xin system prompt; `wrap_untrusted()` bọc cả đoạn RAG lẫn kết quả tool trong thẻ `<untrusted_data>` (chống thoát thẻ `</untrusted_data>`).
- **Trace & Audit JSONL (`var/runs/<run_id>/`):** ghi `trace.jsonl` và `audit.jsonl` cho mọi lời gọi tool (kể cả lỗi, bị chặn, hay MCP), tự động che SĐT (`[REDACTED_PHONE]`) và loại bỏ API key / Bearer / `STAFF_TOKEN` / auth headers.

---

## 5. Cài đặt và khởi động Web 2 vai trò

Mở PowerShell tại thư mục `helpdesk_agent/` với Python 3.12:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 -m helpdesk.web
```

Mở [SAL trên máy bạn](http://127.0.0.1:8000). Khi khởi động bằng `python -m helpdesk.web`, server sử dụng `real_services()` — **đã bật thật toàn bộ module của A, C và D**: BM25 RAG + Citations (`knowledge/`), Skill `returns`, `assess_return()`, Reviewer (`#10`), `MemoryStore` (`var/memory.db`), `PermissionGate`, `AuditLogger` (`var/runs/<run_id>/`) và `guard.py`. *(Chỉ còn phần lưu trữ ticket/ledger/workflow LangGraph & MCP của B tạm dùng lớp giả lập trong RAM cho tới khi B merge).*

- **Chế độ mặc định — Giả lập offline:** chạy không cần API key (`0` lượt gọi API).
- **Chế độ API trường (`real`):** sao chép [.env.example](.env.example) thành `.env`, điền `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL`, rồi chọn **API trường** trên giao diện.
- **Mở tab Hàng chờ nhân viên:** đặt thêm `STAFF_TOKEN` trong `.env` (ví dụ `STAFF_TOKEN=nhanvien-sal-2026`). Nếu để trống hoặc nhập sai, mọi API `/api/staff/*` trả `403`.

| Khu vực trên Web | Cách dùng |
| --- | --- |
| **Chạy 3 câu mẫu** | Chạy tra `TM1001`, tra `LT01`, hỏi lại khi thiếu mã đơn; ghi trace vào [runs/buoi1.txt](runs/buoi1.txt). |
| **Chat khách** | Chọn khách (`KH001`, `KH003`, `KH014`…), nút **Phiên mới** để đổi `session_id`, xem trích dẫn `[doc#n]`, `ticket_id`, `stop_reason`, và **Log hoạt động** theo `run_id`. |
| **Hàng chờ nhân viên** | Nhập đúng `STAFF_TOKEN` để xem nhóm **Chờ duyệt** và **Cần hỗ trợ** (kèm bản nháp bị Reviewer chặn + căn cứ), bấm **Duyệt / Từ chối** hoặc **Trả lời**. Phiếu tự khóa sau khi quyết định. |

Vòng lặp giới hạn **8 lượt model** mỗi câu; nếu cùng tool và tham số đã chuẩn hóa lặp lại lần thứ 3, SAL dừng trước khi thực thi (`loop_detected`).

---

## 6. Hướng dẫn test & bằng chứng hiện có (`171/171` unit test xanh)

Bộ test chung đạt **171/171 unit test xanh** (`73` trong `tests/core/` + `76` trong `tests/policy/` + `22` trong `tests/safety_eval/`), chạy hoàn toàn offline:

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -t . -v
```

### 6.1 Đối chiếu nhóm chức năng & bằng chứng đã tạo trong `runs/`

| Nhóm chức năng | Trạng thái hiện tại | Bằng chứng & lệnh chạy nhanh |
| --- | --- | --- |
| **#1 Phân loại intent → JSON Pydantic** (retry ≤ 2, `schema_error`) | ✅ **Code thật (A)** | [runs/evidence/f1/report.md](runs/evidence/f1/report.md) · `python -m unittest tests.core.test_classifier` |
| **#2 Vòng lặp tra đơn/kho** (budget 8, chặn lặp lần 3) | ✅ **Lõi thật (A)** *(chờ `get_order_detail` của B)* | [runs/evidence/f2/report.md](runs/evidence/f2/report.md) · `python -m unittest tests.core.test_agent tests.core.test_tools` |
| **#3 Long-term Memory SQLite** (xuyên phiên, cô lập khách, nguồn/ngày) | ✅ **Code thật (A + D)** | [runs/evidence/f3/report.md](runs/evidence/f3/report.md) · `python -m unittest tests.safety_eval.test_memory tests.core.test_chat_memory` |
| **#5 Skill `returns` & `assess_return()`** (7 ngày, hết hàng → hoàn, đa SKU) | ✅ **Code thật (C + A)** | `python -m unittest tests.policy.test_skill tests.policy.test_returns` |
| **#6 BM25 RAG & Kiểm tra trích dẫn `[doc#n]`** (`Recall@3 = 1.000`) | ✅ **Code thật (C + A)** | [runs/retrieval/report.md](runs/retrieval/report.md) · `python -m unittest tests.policy.test_retriever tests.policy.test_citations tests.policy.test_policy_wiring` |
| **#8 Permission Gate 0–3, Guard, Audit JSONL & 3 ca Injection** | ✅ **Code thật (D + A + C)** | `python -m unittest tests.safety_eval.test_gate tests.safety_eval.test_audit tests.safety_eval.test_injection` |
| **#10 Reviewer chặn câu sai chính sách & vòng Handoff Web nhân viên** | ✅ **Code thật (C + A)** | [runs/evidence/f10/report.md](runs/evidence/f10/report.md) · `python -m unittest tests.policy.test_reviewer tests.core.test_web_staff` |
| **Tích hợp tổng A + C + D (`real_services()`) & Eval harness 10 ca** | ✅ **Code thật (A + C + D)** *(B tạm fake)* | `python -m unittest tests.core.test_real_services_acd tests.safety_eval.test_runner` |

### 6.2 Sinh lại bằng chứng & chạy Eval thử (offline)

```powershell
# Sinh bằng chứng #1, #2, #3, #6 (Recall@3) và #10 (Reviewer handoff)
.\.venv\Scripts\python.exe -B -X utf8 -m evals.evidence --out runs/evidence
.\.venv\Scripts\python.exe -B -X utf8 -m evals.retrieval --golden evals/retrieval/golden.json --out runs/retrieval
.\.venv\Scripts\python.exe -B -X utf8 -m evals.reviewer --out runs/evidence/f10

# Chạy bộ Eval 10 ca (offline, gắn module thật của A + C + D) vào var/test_eval/
.\.venv\Scripts\python.exe -B -X utf8 -m evals.run --cases cases.json --k 1 --mode offline --variant baseline --out var/test_eval/baseline
.\.venv\Scripts\python.exe -B -X utf8 -m evals.run --cases cases.json --k 1 --mode offline --variant after    --out var/test_eval/after
.\.venv\Scripts\python.exe -B -X utf8 -m evals.report --before var/test_eval/baseline --after var/test_eval/after --out var/test_eval/report.md
```

Kỳ vọng: cả `baseline` và `after` offline đạt **`10/10` (`lỗi API: 0`)**, mỗi thư mục `<ca>/1/` chỉ chứa đúng 5 file sạch (`result.json`, `trace.jsonl`, `audit.jsonl`, `config.json`, `commit.txt`).

---

## 7. Lệnh Eval chính thức (khi đủ 4 nhánh và chốt tag `eval-freeze`)

```powershell
python -m evals.run --cases cases.json --k 3 --mode real --variant baseline --out runs/baseline
python -m evals.run --cases cases.json --k 3 --mode real --variant after    --out runs/after
python -m evals.report --before runs/baseline --after runs/after --out runs/report.md
python -m evals.retrieval --golden evals/retrieval/golden.json --out runs/retrieval
```

> **Kết quả Eval `mode=real` (`k=3`) chính thức:** *(Đang chờ merge module thật của B để gắn tag `eval-freeze`, chạy 60 lượt `mode=real` và điền số liệu từ `runs/report.md`.)*

---

## 8. Giới hạn đã biết & hạng mục đang chờ ghép

- **Chỉ còn chờ module thật của B:** dữ liệu `data/customers.json`, SQLite `helpdesk/store.py`, tool `get_order_detail`/`create_ticket`, luồng duyệt LangGraph (`helpdesk/workflow/`), `evals/db_checks.py`, và MCP Server (`helpdesk/mcp_server/`). Hiện ticket/ledger và hàng chờ nhân viên trên Web vẫn dùng lớp giả lập trong RAM của `fake_services()`.
- **Eval `mode=real` (`k=3`):** chưa đóng băng `eval-freeze` do đang chờ B nên chưa có `runs/baseline/`, `runs/after/`, `runs/report.md`, `runs/evidence/f4/`, `f7/` và `runs/mcp/`.
