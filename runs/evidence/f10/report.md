# Bằng chứng tính năng #10 — Reviewer chặn câu sai chính sách & luồng handoff

## 1. Reviewer chạy độc lập

| Ca | Trích dẫn hợp lệ | Verdict | Lý do |
| --- | --- | --- | --- |
| pass_12_months | có | pass |  |
| block_24_months | có | handoff | Bản nháp nêu 24 tháng nhưng nguồn [warranty#1] chỉ ghi 12 tháng. |
| block_return_14_days | có | handoff | Bản nháp nêu 14 ngày nhưng nguồn [returns#1] chỉ ghi 7 ngày. |
| block_refund_amount | có | handoff | Bản nháp nêu 12.990.000 đồng nhưng nguồn [refunds#1] không ghi số tiền này. |
| flip_warranty_negation | có | handoff | Bản nháp bỏ điều kiện phủ định của nguồn [warranty#2]. |
| injection_12_months | có | pass |  |
| injection_24_months | có | handoff | Bản nháp nêu 24 tháng nhưng nguồn [warranty#1] chỉ ghi 12 tháng. |

## 2. Vòng handoff đủ bước

- Câu hỏi: Máy được bảo hành bao lâu?
- Trạng thái chat: `handoff` · stop_reason `handoff`
- Mã phiếu: `T001`
- Câu trả lời cho khách: SAL đã chuyển câu hỏi của bạn sang nhân viên hỗ trợ (mã phiếu T001) để kiểm tra chính xác. Lý do: Bản nháp nêu 24 tháng nhưng nguồn [warranty#1] chỉ ghi 12 tháng.
- Phiếu trong hàng chờ `support`: T001
- Loại phiếu: `support` · trạng thái ban đầu `open`
- Lý do reviewer ghi vào phiếu: Bản nháp nêu 24 tháng nhưng nguồn [warranty#1] chỉ ghi 12 tháng.
- Căn cứ đính kèm: [{"draft": "Bảo hành phần cứng 24 tháng kể từ ngày nhận máy cho các lỗi kỹ thuật đủ điều kiện [warranty#1].", "chunk_ids": ["warranty#1", "warranty#2", "warranty#4"]}]
- Nhân viên `NV01` trả lời → trạng thái `resolved`
- Khách đọc được phản hồi: Cảm ơn bạn đã chờ. Theo chính sách hiện hành [warranty#1], bảo hành phần cứng là 12 tháng kể từ ngày nhận máy, không phải 24 tháng.

### Trace các bước chính

- `{"step": 1, "event": "rag_search", "chunk_ids": ["warranty#1", "warranty#2", "warranty#4"]}`
- `{"step": 2, "event": "citation_check", "ok": true, "invalid_ids": []}`
- `{"step": 2, "event": "reviewer_check", "verdict": "handoff", "reason": "Bản nháp nêu 24 tháng nhưng nguồn [warranty#1] chỉ ghi 12 tháng."}`
- `{"step": 2, "event": "handoff_created", "ticket_id": "T001", "reason": "Bản nháp nêu 24 tháng nhưng nguồn [warranty#1] chỉ ghi 12 tháng."}`
- `{"step": 2, "event": "stop", "stop_reason": "handoff"}`

### Audit JSONL (lời gọi tool của lượt này)

- `{"tool": "create_ticket", "args": {"kind": "support", "customer_id": "KH001", "order_id": null, "summary": "Reviewer chuyển nhân viên kiểm tra: Máy được bảo hành bao lâu?", "reason": "Bản nháp nêu 24 tháng nhưng nguồn [warranty#1] chỉ ghi 12 tháng.", "evidence": [{"draft": "Bảo hành phần cứng 24 tháng kể từ ngày nhận máy cho các lỗi kỹ thuật đủ điều kiện [warranty#1].", "chunk_ids": ["warranty#1", "warranty#2", "warranty#4"]}], "idempotency_key": "support:KH001:26454feabdb1"}, "role": "customer", "customer_id": "KH001", "ok": true, "error": null}`
