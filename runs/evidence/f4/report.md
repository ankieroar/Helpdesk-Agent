# Bằng chứng tính năng #4 — Tool ghi `create_ticket` & Tool Contract

| Ca | `ok` | Mã phiếu / Lỗi | Ghi chú |
| --- | --- | --- | --- |
| Tạo nháp hoàn tiền `TM1003` | `True` | `T001` (`status=draft`) | `duplicate=False` |
| Gọi lại cùng `idempotency_key` | `True` | `T001` | `duplicate=True` (không nhân đôi) |
| `kind=return` thiếu `order_id` | `False` | `MISSING_ORDER_ID` | `Vui lòng cung cấp mã đơn hàng (ví dụ TM1003) để tạo phiếu đổi trả hoặc hoàn tiền.` |
| `kind=support` không cần `order_id` | `True` | `T002` (`status=open`) | `order_id=None` |
| Khách khác tạo phiếu trên `TM1003` | `False` | `FORBIDDEN` | `Bạn chỉ có thể tạo phiếu đổi/hoàn trên đơn hàng thuộc tài khoản của mình.` |

- Tổng số phiếu trong SQLite: **2** (`T001`, `T002`) · số dòng ledger: **0**.
