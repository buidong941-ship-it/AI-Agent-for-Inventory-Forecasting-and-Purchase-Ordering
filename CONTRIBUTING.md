# Góp thay đổi và kiểm thử

Chạy từ root repo (`src/`, `dashboard/`, `tests/`). Dùng Python 3.13 để bám môi trường triển khai; [Dockerfile](Dockerfile) và [requirements.lock](requirements.lock) ghi phiên bản runtime chuẩn của repo. Giữ môi trường phát triển và DB demo tách khỏi dữ liệu vận hành.

## Chuẩn bị một bản checkout sạch

Không chép `.env`, token, DB hoặc outbox thật vào checkout dùng để kiểm thử. Các lệnh dưới đây dùng DB/fixture mô phỏng. Tạo và dùng venv riêng:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock -r requirements-dev.txt
```

Trên Linux/macOS, dùng `python3.13 -m venv .venv` rồi thay đường dẫn Python bằng `.venv/bin/python`. Lock được ghi nhận trên Linux; nếu platform không cài được đúng lock, xem [phân biệt môi trường Windows và Linux](README.md#2-mở-ui-trên-laptop). Ghi phiên bản Python và thư viện thực tế trong mô tả PR nếu không dùng đúng lock.

## Chạy đúng lớp kiểm thử

Các lệnh dùng `python` từ venv đã kích hoạt (hoặc thay bằng đường dẫn venv ở trên).

| Phạm vi PR | Lệnh kiểm thử đầu tiên | Điều nên đối chiếu |
| --- | --- | --- |
| Dự báo/chính sách/đơn mua | `python -m pytest -q tests/test_forecasting.py tests/test_inventory.py tests/test_po_builder.py` | Đơn vị, lượng chốt, giới hạn ngân sách và đối chứng |
| Quyền và thao tác qua API hoặc phiếu chat | `python -m pytest -q tests/test_api.py tests/test_proposals.py` | Người không có quyền bị chặn; đề xuất không tự ghi vào DB |
| Streamlit | `python -m pytest -q tests/test_dashboard.py tests/test_dashboard_overview.py tests/test_dashboard_detail_views.py` | AppTest; nếu có đổi luồng, thử thật một lần với đăng nhập bật và DB demo riêng |
| Giao nhận, gửi lại, cache, khôi phục | `python -m pytest -q tests/test_production_properties.py` | Bất biến nghiệp vụ và trạng thái giữ nguyên khi yêu cầu lặp hoặc bị chặn |

Trước khi gửi PR, chạy bộ offline và hiện lý do nếu có bài bị bỏ qua:

```text
python -m pytest -q -r s --deselect tests/agent_scenarios/test_scenarios.py::test_scenarios_with_real_llm
```

Lệnh loại riêng một integration test cần API thật. Fixture đặt `LLM_PROVIDER=offline`, `APP_MODE=demo` và mặc định bypass xác thực cho test; không đưa các cờ dành cho pytest sang deploy. Nếu còn bài skip, đọc lý do trước khi kết luận phần liên quan đã được kiểm tra. Kiểm thử theo luật và AppTest không đo độ chính xác của LLM thật hoặc thay thế thử nghiệm trình duyệt.

## Gửi PR có thể kiểm chứng

- Mô tả một hành vi có thể quan sát được, tác động đến vai trò hoặc dữ liệu nào, bước kiểm thử và phần chưa xác minh. Với UI, dùng ảnh từ DB mô phỏng, không đưa thông tin đăng nhập lên ảnh.
- Nếu thay đổi rule hoặc API, nêu rõ trường hợp bị chặn và dữ liệu nào không được đổi khi chặn. Nếu chỉ đổi phần hiển thị, giữ nguyên đơn vị, kiểm tra quyền và đường gọi service.
- Giữ các CSV/ảnh/thước đo đã lưu trong `docs/report/results/` làm hồ sơ lịch sử. Lần đánh giá mới dùng thư mục đầu ra khác; ghi seed, cấu hình, source và môi trường như [hướng dẫn tái lập](docs/REPRODUCIBILITY.md). Test đọc artifact không thay cho chạy lại thí nghiệm.
- Không đính kèm `.env`, mật khẩu/hash người dùng, key LLM, token Telegram/Kaggle, DB thật hoặc log đơn hàng thật. Chỉ commit fixture mô phỏng được phép chia sẻ.
