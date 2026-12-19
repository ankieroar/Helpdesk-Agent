# Bằng chứng tính năng #1 — Phân loại intent → JSON Pydantic & Retry ≤ 2

| Ca | Trạng thái | `stop_reason` | Số lượt model | Ghi chú |
| --- | --- | --- | --- | --- |
| Hợp lệ (`TM1001`) | `answered` | `answered` | 3 | `intent=order_status` |
| Sai JSON 1 lần → retry thành công | `answered` | `answered` | 4 | Tự phục hồi ở lượt phân loại thứ 2 |
| Sai JSON quá 2 lần retry | `schema_error` | `schema_error` | 3 | Dừng sạch với `schema_error` |
