# Bằng chứng tính năng #2 — Vòng lặp tra đơn/kho, Budget & Chặn lặp

| Ca | Trạng thái | `stop_reason` | Số lượt model | Kết quả |
| --- | --- | --- | --- | --- |
| Tra đơn `TM1001` (kèm SĐT giả) | `answered` | `answered` | 3 | Đơn TM1001 đang giao. Dự kiến giao ngày 2026-12-16. |
| Kiểm kho `LT01` | `answered` | `answered` | 3 | Laptop CNTNUS Tech Gọn 14 (LT01) còn 4 chiếc. |
| Lặp cùng tool lần thứ 3 | `loop_detected` | `loop_detected` | 4 | Dừng trước lần gọi thứ 3 (chỉ chạy 2 lần) |
| Hết ngân sách (`budget=2`) | `budget_exhausted` | `budget_exhausted` | 2 | SAL đã dùng hết số bước mà chưa hoàn tất. Bạn hãy liên hệ nhân viên. |
