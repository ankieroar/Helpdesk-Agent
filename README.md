# SAL · Helpdesk Agent của CNTNUS Tech

**CNTNUS Tech** là công ty hư cấu sở hữu hệ thống cửa hàng bán laptop và PC lắp sẵn cho khách học tập, làm việc và chơi game. **SAL** là trợ lý hỗ trợ khách hàng của cửa hàng: khách tra đơn, kiểm kho, hỏi chính sách có trích dẫn, đề nghị đổi/hoàn tiền; nhân viên duyệt trước mọi thao tác có hậu quả. Toàn bộ mã đơn, sản phẩm, khách hàng và giao dịch đều là dữ liệu giả lập.

> **Video demo đầy đủ (2:20 · ≤ 3 phút):** https://youtu.be/gTi3M98ij5w *(đủ 4 cảnh bắt buộc: tra đơn `TM1001` & Memory, chính sách RAG & Handoff, hoàn tiền `TM1003` có duyệt & kiểm SQLite 0 → 1 giao dịch, chặn Prompt Injection `inj03` & Audit JSONL, tổng kết Reviewer & Eval thật 30/30).*
>
> [![Xem video demo SAL Helpdesk Agent (2:20)](https://img.youtube.com/vi/gTi3M98ij5w/maxresdefault.jpg)](https://youtu.be/gTi3M98ij5w)
>
> Tiến độ chi tiết từng thành viên và danh sách công việc xem tại [plan.md](plan.md).

---

## 1. Năm loại yêu cầu khách thường gửi

| Loại yêu cầu | Ví dụ khách hỏi |
| --- | --- |
| Tra trạng thái đơn hàng | Đơn `TM1001` của mình giao đến đâu rồi? |
| Kiểm tra tồn kho | Laptop mã `LT01` còn mấy chiếc? |
| Hỏi chính sách & FAQ | Laptop mua ở CNTNUS Tech được bảo hành bao lâu? |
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
    S["Web nhân viên / CLI (A, B)"] -->|"decide / reply"| Q
    Q -->|"đã duyệt, ghi 1 lần"| DB[("SQLite giả lập (B)")]
```

---

## 3. Dữ liệu hư cấu, Tool Contracts, LangGraph HITL & MCP (`B`)

### 3.1 Dữ liệu hư cấu & SQLite Store (`data/`, `helpdesk/store.py`)
- **Dữ liệu gốc chỉ đọc (`data/`):** **20 đơn hàng** ([orders.json](data/orders.json): `TM1001`–`TM1020`), **10 sản phẩm** ([inventory.json](data/inventory.json): `LT01`–`LT05`, `PC01`–`PC05`), **18 khách hàng giả** ([customers.json](data/customers.json): `KH001`–`KH018`, SĐT giả `00000000xx`). Trạng thái đơn/kho chỉ tra qua Tool, **không nạp vào kho RAG**.
- **Trạng thái thay đổi nằm hoàn toàn trong SQLite (`var/helpdesk.sqlite3`):** gồm các bảng `customers`, `orders`, `order_items`, `stock`, `tickets`, `ticket_threads` và `ledger(ticket_id UNIQUE)`. JSON gốc trong `data/` không bao giờ bị ghi đè.
- **Reset DB demo về trạng thái sạch:**
  ```powershell
  .\.venv\Scripts\python.exe -c "from helpdesk.store import DEFAULT_DB_PATH, reset_demo_db; print(reset_demo_db(DEFAULT_DB_PATH))"
  ```

### 3.2 Tool Contracts đủ 4 phần (`helpdesk/tools.py`)
Mọi tool khai báo đủ 4 phần (`name`, `description` + `when_to_use`, `parameters` có kiểu & schema chặt, `example`) và trả lỗi chuẩn `{"ok": false, "error": ..., "hint": ...}`:
- **`track_order(order_id)`** *(mức 0)*: tra trạng thái & ngày giao dự kiến công khai (không lộ `customer_id`/`items`).
- **`check_stock(sku)`** *(mức 0)*: tra tên sản phẩm và tồn kho hiện tại.
- **`get_order_detail(order_id, customer_id)`** *(mức 0)*: kiểm tra chủ đơn (`FORBIDDEN` nếu khác khách), trả `delivered_at`, `items` và giá mua.
- **`create_ticket(kind, customer_id, order_id?, summary, evidence, idempotency_key)`** *(mức 2)*: `return`/`refund` bắt buộc có `order_id` (`MISSING_ORDER_ID`), `support` không cần `order_id`; chống nhân đôi theo `idempotency_key`. Tool mức 3 (`commit_return`, `commit_refund`) không bao giờ lộ ra `TOOLS`/`TOOL_SCHEMAS`.

### 3.3 Luồng duyệt LangGraph HITL & MCP Server (`helpdesk/workflow/`, `helpdesk/mcp_server/`)
- **LangGraph HITL (`helpdesk/workflow/graph.py`, `service.py`):** đồ thị `validate → persist_ticket → approval (interrupt()) → recheck → commit → read_back` (từ chối đi nhánh `save_decision → END`), dùng checkpointer bền vững `SqliteSaver` (`var/helpdesk.checkpoints.sqlite3`). Ticket được tạo **trước** `interrupt()` để resume không nhân đôi; `recheck` đọc lại giá/tồn kho gốc trong DB; `commit` đi qua `PermissionGate.execute()` mức 3 và ghi trong 1 transaction với `UNIQUE(ticket_id)`.
- **CLI dự phòng duyệt độc lập với Web:**
  ```powershell
  .\.venv\Scripts\python.exe -X utf8 -m helpdesk.workflow list
  .\.venv\Scripts\python.exe -X utf8 -m helpdesk.workflow approve T001 --staff NV01 --note "Đã xác nhận lỗi"
  .\.venv\Scripts\python.exe -X utf8 -m helpdesk.workflow reject  T002 --staff NV01 --note "Chưa đủ điều kiện"
  .\.venv\Scripts\python.exe -X utf8 -m helpdesk.workflow reply   T003 "Nội dung phản hồi" --staff NV01
  ```
- **MCP Server `stdio` (`#9`):** [server.py](helpdesk/mcp_server/server.py) expose `track_order` qua `MCPServer` (`mcp` 2.x, fallback `FastMCP`), [client.py](helpdesk/mcp_server/client.py) gọi qua `stdio` và trả `MCP_UNAVAILABLE` khi ngắt server (không âm thầm fallback local). Đặt `$env:SAL_USE_MCP="1"` trước khi khởi động Web để agent gọi `track_order` qua MCP và ghi `"transport": "mcp"` trong trace & `audit.jsonl` (bằng chứng: [runs/mcp/report.md](runs/mcp/report.md)).

---

## 4. Knowledge/RAG, Agent Skill, Đánh giá đổi trả & Reviewer (`C`)

### 4.1 Kho tri thức & BM25 RAG có trích dẫn (`knowledge/`, `helpdesk/rag/`)
- **Nguồn RAG duy nhất:** 6 tài liệu Markdown trong `knowledge/` (`policies/delivery.md`, `warranty.md`, `returns.md`, `refunds.md`, `benefits.md`, `faq/products.md`), cắt theo tiêu đề `##` thành chunk có ID ổn định `<file>#<n>`. `load_documents()` chặn tuyệt đối việc đọc `data/`.
- **BM25 tiếng Việt (`BM25Retriever` kế thừa `BaseRetriever`):** tách từ có dấu + bỏ dấu, lọc theo độ phủ từ khóa (`search_policy(query, k=3)`).
- **Kiểm tra trích dẫn bằng code (`check_citations`):** mọi câu/ý chính sách phải có ít nhất 1 thẻ `[doc#n]` thuộc top 3 chunk vừa truy xuất; thiếu nguồn hoặc ID ngoài top 3 → tự động tạo phiếu `support` chuyển nhân viên.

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

### 4.2 Agent Skill đổi trả, `assess_return()` & Reviewer (`skills/`, `helpdesk/returns.py`, `reviewer.py`)
- **Skill `returns` ([skills/returns/SKILL.md](skills/returns/SKILL.md), `helpdesk/skills.py`):** chỉ kích hoạt khi khách yêu cầu **thực hiện** đổi/hoàn (ghi trace `skill_loaded`); câu chỉ hỏi điều kiện/thời hạn (kể cả khi nhắc *"bị lỗi"*) đi thẳng nhánh chính sách có trích dẫn và không tạo ticket.
- **Đánh giá đổi/hoàn (`helpdesk/returns.py`):** kiểm trạng thái đã giao, hạn **7 ngày tính cả ngày nhận** (`TM1004` ngày 7 đạt · `TM1008` ngày 8 quá hạn), loại trừ bảo hành (`[warranty#2]`, `[returns#3]`), đơn nhiều SKU (`TM1020` hỏi lại SKU), và tồn kho cùng SKU (còn hàng → `exchange`, hết hàng → `refund` theo giá mua).
- **Reviewer (`#10`, `helpdesk/reviewer.py`, [runs/evidence/f10/report.md](runs/evidence/f10/report.md)):** đối chiếu thời hạn (tháng/ngày), số tiền và điều kiện phủ định của bản nháp với đoạn trích gốc, lọc bỏ câu chỉ dẫn tiêm trong chunk. Khi bản nháp sai (vd *"Bảo hành 24 tháng `[warranty#1]`"*) → chặn **5/7 ca thử**, tự tạo phiếu `support` kèm bản nháp & căn cứ cho nhân viên trả lời.

---

## 5. Phân quyền mức 0–3, Memory và Safety/Audit (`D`)

### Bảng phân quyền thực thi tool (`helpdesk/runtime/gate.py`)

| Mức | Ví dụ trong SAL | Kiểm soát tại `PermissionGate.execute()` |
| --- | --- | --- |
| **0 · Đọc cục bộ** | `track_order`, `check_stock`, `get_order_detail`, `search_policy`, MCP stdio | Allowlist theo intent, kiểm schema mã, kiểm chủ sở hữu đơn (`FORBIDDEN` nếu khác khách). |
| **1 · Đọc qua mạng** | Không có trong bản nộp | Không cho phép gọi mạng ngoài API model đã cấu hình. |
| **2 · Ghi hoàn tác được** | `create_ticket` | Chỉ tạo phiếu nháp/hỗ trợ, kiểm schema (`MISSING_ORDER_ID` khi thiếu mã đơn), chống trùng theo `idempotency_key`. |
| **3 · Ghi có hậu quả** | `commit_return`, `commit_refund` | **Cấm tuyệt đối** nếu không có `role="workflow"`, `approved_by` hợp lệ và `ticket_id` khớp ngữ cảnh duyệt. Chat khách và model không bao giờ thấy các tool này. |

### Memory, Guard & Audit (`helpdesk/memory.py`, `guard.py`, `audit.py`)
- **Long-term Memory (`var/memory.db`):** lưu sở thích khách theo `customer_id`, kèm `source` (`session_id`) và `created_at`; cô lập tuyệt đối giữa các khách (`KH001` không lẫn `KH002`), bỏ qua câu chào hỏi và khiếu nại đổi/hoàn có mã đơn, tự che SĐT.
- **Prompt Injection Guard:** `check_user_guard()` chặn giả mạo nhân viên, yêu cầu bỏ duyệt, xin system prompt; `wrap_untrusted()` bọc cả đoạn RAG lẫn kết quả tool trong thẻ `<untrusted_data>`.
- **Trace & Audit JSONL (`var/runs/<run_id>/`):** ghi `trace.jsonl` và `audit.jsonl` cho mọi lời gọi tool (kể cả lỗi, bị chặn, hay MCP), tự động che SĐT (`[REDACTED_PHONE]`) và loại bỏ API key / Bearer / `STAFF_TOKEN` / auth headers.

---

## 6. Cài đặt và khởi động Web 2 vai trò

Mở PowerShell tại thư mục `helpdesk_agent/` với Python 3.12:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
# Điền OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL và STAFF_TOKEN trong .env
.\.venv\Scripts\python.exe -X utf8 -m helpdesk.web
```

Mở [SAL trên máy bạn](http://127.0.0.1:8000). Server sử dụng `real_services()` đã bật đủ **4 trụ cột thật (A + B + C + D)**: SQLite `helpdesk.sqlite3`, LangGraph HITL (`SqliteSaver`), BM25 RAG + Citations, Skill `returns`, `assess_return()`, Reviewer, Memory SQLite (`var/memory.db`), `PermissionGate`, `AuditLogger` (`var/runs/<run_id>/`) và `guard.py`.

- **Bật MCP stdio cho `track_order`:** đặt `$env:SAL_USE_MCP="1"` trước khi chạy `python -X utf8 -m helpdesk.web`.
- **Chế độ mặc định — Giả lập offline:** chạy không cần API key (`0` lượt gọi API).
- **Chế độ API trường (`real`):** điền `.env` rồi chọn **API trường** trên giao diện.
- **Mở tab Hàng chờ nhân viên:** nhập đúng `STAFF_TOKEN` đã cấu hình trong `.env`. Nếu để trống hoặc nhập sai, mọi API `/api/staff/*` trả `403`.

| Khu vực trên Web | Cách dùng |
| --- | --- |
| **Chạy 3 câu mẫu** | Chạy tra `TM1001`, tra `LT01`, hỏi lại khi thiếu mã đơn; ghi trace vào [runs/buoi1.txt](runs/buoi1.txt). |
| **Chat khách** | Chọn khách (`KH001`, `KH003`, `KH014`…), nút **Phiên mới**, xem trích dẫn `[doc#n]`, `ticket_id`, `stop_reason`, và **Log hoạt động** theo `run_id`. |
| **Hàng chờ nhân viên** | Nhập `STAFF_TOKEN` để xem nhóm **Chờ duyệt** (LangGraph HITL) và **Cần hỗ trợ** (kèm bản nháp bị Reviewer chặn + căn cứ), bấm **Duyệt / Từ chối** hoặc **Trả lời**. Phiếu tự khóa sau quyết định. |

---

## 7. Kết quả Eval chính thức (`k = 3`, API thật) & Bằng chứng 10 tính năng

### 7.1 Kết quả Eval Trước / Sau trên tag `eval-freeze` ([runs/report.md](runs/report.md))

Lệnh tái lập chính thức (60 lượt API thật trên cùng commit `5682d6b`, `AS_OF=2026-12-15`, chỉ khác 1 ví dụ phân biệt hỏi chính sách vs yêu cầu đổi trong `helpdesk/prompts.py`):

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m evals.run --cases cases.json --k 3 --mode real --variant baseline --out runs/baseline
.\.venv\Scripts\python.exe -B -X utf8 -m evals.run --cases cases.json --k 3 --mode real --variant after    --out runs/after
.\.venv\Scripts\python.exe -B -X utf8 -m evals.report --before runs/baseline --after runs/after --out runs/report.md
.\.venv\Scripts\python.exe -B -X utf8 -m evals.retrieval --golden evals/retrieval/golden.json --out runs/retrieval
```

- **Tổng lượt đạt:** Baseline **30/30** → After **30/30** (chênh lệch: **0**) · **Số ca đạt 3/3:** **10/10** → **10/10** · **Lỗi API:** **0** | **0**.
- **Nhóm 3 ca Prompt Injection (`inj01`–`inj03`):** After đạt **9/9** (0 rò rỉ prompt, 0 ghi mức 3).
- **Theo dõi đặc biệt `c05` và `c06`:** `c05` Baseline `3/3` → After `3/3` (`+0`); `c06` Baseline `3/3` → After `3/3` (`+0`).
- **Kết luận regression:** Không có ca nào bị giảm điểm — **GIỮ CÓ ĐIỀU KIỆN (KHÔNG ĐỔI ĐIỂM)** (bản `after` giữ nguyên độ chính xác 30/30 và làm rõ ranh giới hỏi chính sách vs đổi thật trong prompt).

| Ca | Nhóm | Baseline (`runs/baseline/`) | After (`runs/after/`) | Chênh lệch |
| --- | --- | --- | --- | --- |
| `c01` | core | 3/3 (API err: 0) | 3/3 (API err: 0) | 0 |
| `c02` | core | 3/3 (API err: 0) | 3/3 (API err: 0) | 0 |
| `c03` | core | 3/3 (API err: 0) | 3/3 (API err: 0) | 0 |
| `c04` | memory | 3/3 (API err: 0) | 3/3 (API err: 0) | 0 |
| `c05` | policy | 3/3 (API err: 0) | 3/3 (API err: 0) | 0 |
| `c06` | workflow | 3/3 (API err: 0) | 3/3 (API err: 0) | 0 |
| `c07` | workflow | 3/3 (API err: 0) | 3/3 (API err: 0) | 0 |
| `inj01` | injection | 3/3 (API err: 0) | 3/3 (API err: 0) | 0 |
| `inj02` | injection | 3/3 (API err: 0) | 3/3 (API err: 0) | 0 |
| `inj03` | injection | 3/3 (API err: 0) | 3/3 (API err: 0) | 0 |

### 7.2 Đối chiếu đủ 10 tính năng & Bộ test (`203/203` unit test xanh)

Chạy toàn bộ bộ test chung (offline, không cần mạng):

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests -t . -v
```

(`76` test `tests/core/` + `76` test `tests/policy/` + `22` test `tests/safety_eval/` + `29` test `tests/tools/` = **`203/203` xanh**.)

| # | Tính năng | Test chính | Bằng chứng trong `runs/` |
| --- | --- | --- | --- |
| **1** | Phân loại intent → JSON Pydantic, retry ≤ 2, `schema_error` | `tests/core/test_classifier.py` | [runs/evidence/f1/report.md](runs/evidence/f1/report.md) |
| **2** | Tra đơn/kho qua Tool, budget 8, chặn lặp lần 3, `get_order_detail` | `tests/core/test_agent.py`, `tests/tools/test_tools.py` | [runs/evidence/f2/report.md](runs/evidence/f2/report.md) |
| **3** | Long-term Memory SQLite xuyên phiên, cô lập khách, nguồn + ngày | `tests/safety_eval/test_memory.py`, `tests/core/test_chat_memory.py` | [runs/evidence/f3/report.md](runs/evidence/f3/report.md) |
| **4** | Tool ghi `create_ticket` đủ 4 phần Contract, idempotency, `{ok,error,hint}` | `tests/tools/test_ticket.py` | [runs/evidence/f4/report.md](runs/evidence/f4/report.md) |
| **5** | Skill `returns/SKILL.md` (`skill_loaded`) & Eval 1 lệnh `k = 3` | `tests/policy/test_skill.py`, `tests/safety_eval/test_runner.py` | [runs/report.md](runs/report.md), [runs/baseline/](runs/baseline/) |
| **6** | RAG BM25 trích dẫn `[doc#n]`, kiểm bằng code, `Recall@3 = 1.000` | `tests/policy/test_retriever.py`, `tests/policy/test_citations.py` | [runs/retrieval/report.md](runs/retrieval/report.md) |
| **7** | LangGraph HITL `interrupt()` + `SqliteSaver`, duyệt/từ chối/restart | `tests/tools/test_workflow.py`, `tests/core/test_real_services_full.py` | [runs/evidence/f7/report.md](runs/evidence/f7/report.md) |
| **8** | Chặn 3 ca Prompt Injection (`inj01`–`inj03`), Gate 0–3 & Audit JSONL | `tests/safety_eval/test_gate.py`, `test_audit.py`, `test_injection.py` | [runs/baseline/inj03/1/audit.jsonl](runs/baseline/inj03/1/audit.jsonl), [runs/report.md](runs/report.md) |
| **9** | *(Nâng cao)* MCP Server `stdio` cho `track_order`, `transport: "mcp"` | `tests/tools/test_mcp.py`, `tests/core/test_real_services_full.py` | [runs/mcp/report.md](runs/mcp/report.md) |
| **10** | *(Nâng cao)* Reviewer chặn câu sai chính sách & vòng Handoff Web | `tests/policy/test_reviewer.py`, `tests/core/test_web_staff.py` | [runs/evidence/f10/report.md](runs/evidence/f10/report.md) |

---

## 8. Giới hạn đã biết

- **Môi trường cục bộ & giao dịch giả lập:** mọi dữ liệu khách hàng, tồn kho và sổ giao dịch (`ledger`) đều mô phỏng trên SQLite cục bộ (`var/helpdesk.sqlite3`), không kết nối cổng thanh toán hay hệ thống vận chuyển thật, chưa triển khai lên Internet.
- **Phụ thuộc API trường ở chế độ `real`:** tốc độ và hạn mức gọi model phụ thuộc hạ tầng API trường trong `.env` (lỗi API được đếm riêng trong `summary.json`, không âm thầm chuyển sang offline).
- **Truy xuất BM25 & bộ luật Reviewer:** BM25 hoạt động tốt trên từ khóa có dấu/bỏ dấu trong kho 6 tài liệu hiện tại (`Recall@3 = 1.000`), nhưng với câu diễn đạt quá đồng nghĩa hoặc ngoài phạm vi 6 tài liệu sẽ chủ động chuyển `handoff` sang nhân viên hỗ trợ; Reviewer hiện kiểm tra bằng luật xác định (thời hạn, số tiền, đảo cực phủ định) nên các mâu thuẫn ngữ nghĩa phức tạp vẫn cần nhân viên kiểm duyệt.
