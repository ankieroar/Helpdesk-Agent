# Bằng chứng tính năng #3 — Long-term Memory SQLite theo khách & Cô lập dữ liệu

- **Lượt 1 (`KH001`, phiên `s1`):** lưu fact vào SQLite (`source=s1`, `created_at=2026-12-15`).
- **Lượt 2 (`KH001`, phiên `s2`, khởi tạo mới `real_services()`):** `Dựa trên nhu cầu bạn đã chia sẻ trước đó ('Mình cần laptop nhẹ để đi học', phiên s1, ngày 2026-12-15), bạn có thể tham khảo dòng Laptop CNTNUS Tech Gọn 14 (LT01). Bạn muốn SAL kiểm tra tồn kho mã nào không?`
- **Lượt 3 (`KH002`, phiên `s9`):** không thấy fact của `KH001` (`kh002_facts=0`).

### Fact đã lưu trong SQLite (`KH001`)

- `{"customer_id": "KH001", "fact": "Mình cần laptop nhẹ để đi học", "source": "s1", "created_at": "2026-12-15"}`
