# Runbook: kiểm tra phiên chạy, sao lưu và khôi phục

Hướng dẫn dành cho người vận hành một máy chủ hoặc demo local. Tái hiện lỗi trên DB demo hoặc bản sao đã được cấp quyền; không cấp cho bản sao quyền gọi Telegram hoặc LLM của phiên thật. Dùng hướng dẫn riêng nếu cần [chạy trên Kaggle](../README.md#3-mở-ui-trên-kaggle).

## Xác định đang hỏng ở đâu

| Dấu hiệu | Kiểm tra trước | Việc tiếp theo |
| --- | --- | --- |
| Mở dashboard không được | Terminal Streamlit còn chạy không; đúng host/cổng chưa? Với Compose, kiểm tra `docker compose ps` và `docker compose logs --tail 100 dashboard api scheduler proxy` trên máy có `.env` hợp lệ. | Đọc lỗi đầu tiên trước khi khởi động lại; không tải cả log có dữ liệu đơn hàng lên nơi công khai. |
| API trả OK nhưng không xem được dữ liệu | `GET /health` chỉ kiểm tra tiến trình. `GET /ready` cần tài khoản có quyền đọc; kiểm tra `database`, `sales_until` và `data_age_days`. | 401: kiểm tra xác thực; 403: kiểm tra vai trò. `database: ok` không thay cho xác minh đã nạp CSV đúng và mới. Nếu demo, ngày tham chiếu là ngày mô phỏng. |
| Bảng hoặc biểu đồ đánh giá trống | Đọc `RESULTS_DIR`, kiểm tra có tệp theo [bảng đầu ra](REPRODUCIBILITY.md#4-tái-lập-wape-và-mô-phỏng-tồn-kho) không. | Không tạo lại mọi thí nghiệm chỉ để mở màn hình tồn kho; các tệp kết quả là đầu vào riêng của màn hình đánh giá. |
| Không lập được đơn mới | Kiểm tra dữ liệu bán, các đơn nháp/chờ duyệt/đã duyệt và lịch sử tại **Vận hành**. | Xử lý đúng đơn đang mở; không đổi ngày, xóa dữ liệu hoặc lặp lại job để bỏ qua chặn. |
| Gửi NCC timeout hoặc chỉ có TXT | Xem lần gửi trong **Vận hành**. `exported` chỉ là file, `sending` đang chờ, `unknown` chưa rõ đã gửi. | Kiểm tra kênh thực tế; chỉ đối soát theo bằng chứng. Đừng bấm gửi lại khi chưa biết nhà cung cấp đã nhận hay chưa. |
| Không thấy đơn ở màn nhập kho | Kiểm tra đúng PO và quyền thủ kho/quản lý; màn **Nhận hàng** chỉ liệt kê đơn đã gửi, chưa nhận đủ. | Không sửa trạng thái trong DB. Đối chiếu số lượng theo đơn vị lẻ của từng SKU. |

Local: API ở `http://127.0.0.1:8000` nếu đã bật [Uvicorn](../README.md#tùy-chọn-mở-api-hoặc-dùng-dữ-liệu-thật). Qua Caddy: gọi `https://DOMAIN/api/health` và `https://DOMAIN/api/ready`. Nhập thông tin đăng nhập qua giao diện Swagger hoặc công cụ hỗ trợ nhắc mật khẩu; không đưa mật khẩu vào URL hoặc nhật ký lệnh.

## Diễn tập sao lưu trên DB demo đã có

Ví dụ PowerShell từ root repo, sau khi đã [tạo demo](../README.md#2-mở-ui-trên-laptop). Kiểm tra đường dẫn thực tế và dùng venv của dự án. Hai lệnh chỉ tạo file mới; không dùng tên đã tồn tại.

```powershell
$env:APP_MODE = 'demo'
$env:DB_PATH = 'data/laptop-demo.db'
if (-not (Test-Path -LiteralPath $env:DB_PATH -PathType Leaf)) {
    throw 'Không tìm thấy DB demo; kiểm tra đường dẫn trước khi sao lưu.'
}
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backup = "data/backups/demo-$stamp.db"
$restore = "data/restore/demo-$stamp.db"

.\.venv\Scripts\python.exe -m src.cli backup $backup
if ($LASTEXITCODE -ne 0) { throw 'Sao lưu thất bại; chưa chạy khôi phục.' }
.\.venv\Scripts\python.exe -m src.cli restore $backup $restore
if ($LASTEXITCODE -ne 0) { throw 'Khôi phục thất bại; giữ nguyên DB đang chạy.' }
```

- **Giữ đúng cặp file**: bản `.db` và `.db.json` cùng tên. Dùng bản sao do CLI tạo để lấy snapshot SQLite nhất quán; không chỉ chép file đang được ghi khi còn WAL. Thư mục sao lưu phải ghi được và hỗ trợ hard link mà CLI dùng để tạo file đích không ghi đè.
- **Đọc bản khôi phục, chưa đưa vào vận hành**: trỏ một phiên demo riêng vào bản khôi phục, dùng outbox riêng, không nối Telegram. So sánh ít nhất một PO mở, lịch sử của nó và một SKU đang về với bản gốc. Không bấm **Gửi NCC** để kiểm tra bản sao.
- **Nếu phục hồi máy thật**: xác nhận nguồn/cặp checksum và phiên bản schema, kiểm tra bản mới riêng rồi dừng mọi tiến trình ghi trước khi đổi DB. Nếu sự cố xảy ra lúc đang gửi, đối chiếu với nhà cung cấp trước khi bật lại scheduler. SQLite đã được khôi phục không có nghĩa tin nhắn ngoài DB được hoàn tác.
- **Lưu ngoài máy chủ**: backup mặc định của scheduler vẫn ở cùng máy. Lưu thêm bản độc lập có kiểm soát quyền truy cập, thử khôi phục định kỳ và không commit DB hoặc manifest có dữ liệu vận hành.

Xem [mã backup/restore](../src/operations.py) và [kiểm thử dữ liệu sau khôi phục](../tests/test_production_properties.py).
