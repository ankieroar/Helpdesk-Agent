# SAL · Helpdesk Agent của CNTNUS Tech

**CNTNUS Tech** là công ty hư cấu sở hữu hệ thống cửa hàng bán laptop và PC lắp sẵn cho khách học tập, làm việc và chơi game. **SAL** là trợ lý hỗ trợ khách hàng của cửa hàng. Mã đơn và mã sản phẩm dưới đây là ví dụ giả lập.

## Năm loại yêu cầu khách thường gửi

| Loại yêu cầu | Ví dụ khách hỏi |
| --- | --- |
| Tra trạng thái đơn hàng | Đơn `TM1001` của mình giao đến đâu rồi? |
| Kiểm tra tồn kho | Laptop mã `LT01` còn mấy chiếc? |
| Hỏi chính sách bảo hành | Laptop mua ở CNTNUS Tech được bảo hành bao lâu? |
| Yêu cầu đổi hoặc trả hàng | Laptop trong đơn `TM1003` bị lỗi màn hình. Mình muốn đổi máy. |
| Yêu cầu hoàn tiền | Mình muốn xin hoàn tiền cho đơn `TM1003`. |

## Khởi động giao diện

Mở PowerShell tại thư mục dự án với Python 3.12 và chạy các lệnh sau.

```powershell
python -m venv .venv-lab
.\.venv-lab\Scripts\python.exe -m pip install -r requirements.txt
.\.venv-lab\Scripts\python.exe -X utf8 -m helpdesk.web
```

Mở [SAL trên máy bạn](http://127.0.0.1:8000). Giao diện có hai nút ở đầu trang.

| Nút | Cách dùng |
| --- | --- |
| **Chạy 3 câu mẫu** | Chạy ba lượt gồm tra đơn TM1001, tra tồn kho LT01 và hỏi lại khi thiếu mã đơn. Kết quả cùng trace được ghi vào [runs/buoi1.txt](runs/buoi1.txt). Nếu Windows chặn ghi file, trang vẫn hiển thị và cho tải kết quả của lượt vừa chạy. |
| **Chat với SAL** | Nhập câu hỏi hoặc gửi trực tiếp mã như `TM1001`. Bật **Dùng tool** để tra dữ liệu. Nếu mã sai, SAL giải thích định dạng và nhớ loại mã cần tra cho lượt tiếp theo. **Xóa đoạn chat** cũng xóa ngữ cảnh đang chờ trong tab. |

**Giả lập offline** là chế độ mặc định. Chế độ này dùng quy tắc mẫu để thử vòng lặp và hai tool trên dữ liệu JSON giả lập mà không cần khóa. Để dùng Qwen qua API trường, điền `OPENAI_API_KEY`, `OPENAI_BASE_URL` và `OPENAI_MODEL` trong `.env` theo [.env.example](.env.example), rồi chọn **API trường** ngay trên giao diện.

Ô **Log hoạt động** hiện số lượt gọi API, lượt model, số lần thực thi tool và lý do dừng. Ở chế độ offline, số lượt gọi API là **0**. Vòng lặp giới hạn **8 lượt model** mỗi câu, tính cả phân loại và sửa JSON. Nếu cùng tool với cùng tham số đã chuẩn hóa được đề xuất lần thứ ba, SAL dừng trước khi thực thi lần đó.
