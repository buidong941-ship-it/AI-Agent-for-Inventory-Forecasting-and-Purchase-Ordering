# AI Agent dự báo nhu cầu và bổ sung hàng

Trợ lý tồn kho cho cửa hàng bán lẻ: dự báo nhu cầu, tính lượng mua, lập đơn theo nhà cung cấp, xin người quản lý duyệt và ghi nhận hàng về. Số liệu được tính bằng code; LLM điều phối và giải thích. Dashboard dùng Streamlit, có thể mở trực tiếp trên laptop hoặc chạy trên Kaggle rồi truy cập bằng trình duyệt.

## 1. Đọc tài liệu nào

| Nhu cầu | Tài liệu |
| --- | --- |
| Thành phần, luồng xử lý, dữ liệu và bảo vệ nghiệp vụ | [Kiến trúc hệ thống](docs/ARCHITECTURE.md) |
| Chức năng và cách thao tác từng màn hình | [Hướng dẫn UI](docs/UI_GUIDE.md) |
| Tự mở UI trên laptop | [Mục 2](#2-mở-ui-trên-laptop) |
| Tự mở UI trên Kaggle | [Mục 3](#3-mở-ui-trên-kaggle) |
| Cách kiểm thử và phạm vi kết quả | [Mục 5](#5-kiểm-thử-và-kết-quả) |
| Thiết kế đề tài ban đầu | [plan.md](plan.md) |

Nếu đã được cung cấp link dashboard, chỉ cần mở link và đăng nhập bằng tài khoản của người vận hành. Không có URL demo thường trực trong repo. Link Cloudflare của Kaggle chỉ tồn tại trong phiên đang chạy.

## 2. Mở UI trên laptop

Hướng dẫn này dành cho **Windows PowerShell**, chạy demo trên máy cá nhân. UI truy cập tại `http://localhost:8501`, không cần tên miền hay FastAPI. Tests và thực nghiệm đánh giá của repo vẫn chạy trên Kaggle.

### Bước 1 Chuẩn bị Python và thư mục

Cài Python 3.13 và mở PowerShell tại thư mục repository. Python 3.13 cùng dòng phiên bản với Dockerfile của dự án.

```powershell
Set-Location 'D:\User\Documents\Job_project\AI Agent for Inventory Demand Forecasting and Automated Replenishment'
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Thay đường dẫn nếu repository ở vị trí khác. Các lệnh dùng trực tiếp Python trong `.venv`, không cần kích hoạt môi trường hoặc đổi execution policy của PowerShell. `requirements.lock` là bộ phiên bản đã ghi nhận trên Linux/Kaggle; môi trường Windows cài trực tiếp có thể khác bộ này. Dùng Docker khi cần bám bộ phiên bản triển khai đã khóa.

### Bước 2 Tạo cấu hình và tài khoản

Tạo `.env` từ mẫu nếu chưa có, không ghi đè cấu hình đang dùng:

```powershell
if (-not (Test-Path -LiteralPath '.env')) {
    Copy-Item -LiteralPath '.env.example' -Destination '.env'
}
.\.venv\Scripts\python.exe -m src.cli password-hash
```

Nhập mật khẩu từ 12 ký tự khi được hỏi. Lệnh chỉ in hash để đặt vào cấu hình. Mở `.env`, chỉnh các dòng sau; thay `HASH_VUA_TAO` bằng toàn bộ hash vừa nhận:

```dotenv
APP_MODE=demo
DEMO_NO_AUTH=0
DB_PATH=data/laptop-demo.db
OUTBOX_DIR=data/laptop-demo-outbox
RESULTS_DIR=docs/report/results
AUTH_USERS='{"quan_ly":{"role":"manager","password_hash":"HASH_VUA_TAO"}}'
LLM_PROVIDER=auto
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
TELEGRAM_ALLOWED_USERS=
```

`laptop-demo.db` tách biệt với DB triển khai. Nếu đã có `.env` dùng dữ liệu thật, lưu bản riêng trước khi sửa và kiểm tra lại `DB_PATH`. Để trống Telegram khi chỉ thử UI để tránh gửi thông báo/đơn thật. `DOMAIN` chưa cần cho cách chạy localhost này.

Chat cần `DEEPSEEK_API_KEY` hoặc `ANTHROPIC_API_KEY`; `TYPESAFE_API_KEY` bật Jev bổ sung. Không có key LLM vẫn có thể tính đơn bằng luồng dự phòng và thao tác UI. Không dùng `LLM_PROVIDER=offline` để suy ra chất lượng AI thật; đó là bộ giả lập cho test.

Biến môi trường của PowerShell có ưu tiên hơn `.env`. Nếu cấu hình không có hiệu lực, kiểm tra phiên shell có đang giữ giá trị cũ của đúng các biến liên quan hay không. Không đưa `.env` hoặc giá trị khóa lên Git.

### Bước 3 Tạo dữ liệu và đơn demo

```powershell
.\.venv\Scripts\python.exe -m src.cli init-demo --n-skus 150
.\.venv\Scripts\python.exe -m src.cli weekly
```

Chờ từng lệnh kết thúc. Khi thiếu key LLM, thông báo dự phòng không tự động có nghĩa việc tính đơn thất bại; kiểm tra phần tóm tắt và danh sách đơn tạo ra. Demo dùng ngày của bộ dữ liệu, không phải tồn kho/ngày giao thật hôm nay.

`init-demo` bỏ qua nếu file DB đã tồn tại. Muốn demo lại từ đầu, đổi `DB_PATH` và `OUTBOX_DIR` sang bộ đường dẫn mới rồi chạy lại; không dùng `--force` trên DB cần giữ.

### Bước 4 Chạy dashboard

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py --server.address 127.0.0.1 --server.port 8501 --server.maxUploadSize 10 --browser.gatherUsageStats false
```

Giữ terminal này đang chạy và mở **http://localhost:8501**. Đăng nhập bằng `quan_ly` và mật khẩu đã tạo, không dùng chuỗi hash làm mật khẩu. Xem [hướng dẫn UI](docs/UI_GUIDE.md) để thực hiện vòng sửa–duyệt–gửi–nhận hàng.

Để dừng, nhấn **Ctrl+C** trong terminal. Đóng tab trình duyệt không tự dừng server. DB vẫn nằm tại `data/laptop-demo.db`, lần mở sau có thể chạy thẳng lệnh Streamlit nếu dữ liệu/cấu hình không đổi.

### Tùy chọn mở API hoặc dùng dữ liệu thật

Nếu cần API docs, mở terminal thứ hai tại cùng repository và chạy:

```powershell
.\.venv\Scripts\python.exe -m uvicorn src.api.main:app --host 127.0.0.1 --port 8000
```

Mở `http://localhost:8000/docs`; các endpoint nghiệp vụ yêu cầu xác thực và quyền phù hợp. Không cần bước này để sử dụng dashboard.

Để dùng CSV thật, dùng DB riêng, đặt `APP_MODE=production`, giữ đăng nhập và chạy `python -m src.cli init-db` bằng Python của `.venv` thay cho `init-demo`. Sau đó nhập danh mục/bán hàng/tồn tại **Dữ liệu** theo [schema CSV](docs/UI_GUIDE.md#7-nhập-csv). Dữ liệu cũ quá ngưỡng sẽ chặn lập/duyệt/gửi mới. Không công khai server localhost lên mạng để thay cho cấu hình máy chủ HTTPS.

## 3. Mở UI trên Kaggle

Laptop ở luồng này chỉ dùng trình duyệt; ứng dụng chạy trên máy Kaggle. Cần tài khoản Kaggle bật được Internet, source hiện tại và [ui_notebook.ipynb](kaggle/ui_notebook.ipynb).

### Bước 1 Tạo Dataset mã nguồn riêng tư

Chuẩn bị các thư mục/file sau, giữ đúng cấu trúc:

```text
src/
dashboard/
docs/                         # hướng dẫn và kết quả mẫu cho UI
requirements.txt
requirements.lock
README.md
```

Có thể kèm `tests/`, `requirements-dev.txt`, `pytest.ini` nếu cần đóng gói để phát triển. Trong `docs/report/results/`, chỉ cần CSV, `backtest_long.csv.gz` và PNG dùng cho màn hình đánh giá; không kèm DB, log hoặc `synthetic_csv`.

Tạo **New Dataset**, đưa source lên và chọn **Private**. Nếu tải bằng ZIP, kiểm tra danh sách file của Dataset sau xử lý: phải nhìn thấy `src/cli.py` dưới một thư mục nguồn. Cell 1 của notebook tìm **source đã giải nén**, không đọc trực tiếp một ZIP chưa bung.

Không đưa `.env`, thư mục credentials, API key hoặc dữ liệu cửa hàng thật vào Dataset demo. Luôn dùng notebook hiện tại trong repo khi source được cập nhật.

### Bước 2 Tạo notebook và cấu hình Secrets

1. Tạo **New Notebook**, dùng **File → Import Notebook** để nhập `kaggle/ui_notebook.ipynb`.
2. Bấm **Add Input** và gắn Dataset source; bật **Internet** trong Settings.
3. Trong **Secrets** của notebook, thêm/cấp quyền các mục cần dùng:

| Secret | Khi nào cần |
| --- | --- |
| `AUTH_USERS` | Đăng nhập dashboard; là JSON tài khoản/hash |
| `DEEPSEEK_API_KEY` hoặc `ANTHROPIC_API_KEY` | Chat bằng LLM thật |
| `TYPESAFE_API_KEY` | Cảnh báo bổ sung bằng Jev |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Bật bot/scheduler và gửi thông báo Telegram |
| `TELEGRAM_ALLOWED_USERS` | ID số người được phép thao tác; cần khi chat quản lý là nhóm |

Nếu đã có hash từ lệnh `password-hash` ở mục laptop, đặt giá trị Secret `AUTH_USERS` như sau, **không bọc thêm nháy đơn bên ngoài JSON**:

```json
{"quan_ly":{"role":"manager","password_hash":"HASH_VUA_TAO"}}
```

Nếu chỉ dùng trình duyệt và chưa có hash, chạy cell 1 để chép source, thêm **một cell tạm** và chạy:

```python
import json, sys
from getpass import getpass
sys.path.insert(0, WORK)
from src.auth import password_hash

password = getpass("Mật khẩu dashboard, tối thiểu 12 ký tự: ")
if len(password) < 12:
    raise ValueError("Mật khẩu cần ít nhất 12 ký tự")
print(json.dumps({"quan_ly": {"role": "manager", "password_hash": password_hash(password)}}))
del password
```

Sao chép JSON in ra vào Secret `AUTH_USERS`, sau đó **xóa cell tạm và output** trước khi lưu/chia sẻ notebook. Mật khẩu nhập qua ô ẩn, không viết trực tiếp vào cell. Quay lại các cell gốc 2–6; bảng thứ tự bên dưới chỉ tính 9 cell code gốc.

Không lưu mật khẩu/khóa thật vào cell notebook. Phải bật quyền truy cập Secrets cho notebook đang dùng; chỉ tạo tên Secret trong tài khoản chưa đủ. Sau khi đổi Secrets, chạy lại cell cấu hình và khởi động lại dịch vụ. Bản push bằng API có thể chưa nhận quyền Secrets của phiên trước; kiểm tra output nạp Secret.

### Bước 3 Chạy cell theo thứ tự

Các số dưới đây đếm **cell code**, không tính cell Markdown. Chạy **1–6 lần lượt**, không bấm **Run All** vì cell 9 dừng UI.

| Cell | Công việc | Kết quả cần thấy |
| --- | --- | --- |
| 1 | Tìm source trong Input, chép vào bản làm việc | Có đường dẫn nguồn, `/kaggle/working/inventory-agent` và danh sách file |
| 2 | Cài thư viện | Kết thúc cài đặt, không có lỗi |
| 3 | Nạp Secrets, đặt demo và đường dẫn dữ liệu | `AUTH_USERS: có`; `RESULTS_DIR` trỏ đúng nơi có kết quả |
| 4 | Tạo DB demo và chạy quy trình tuần | Có tóm tắt đơn; đọc output cả hai lệnh |
| 5 | Bật Streamlit, thêm scheduler nếu có Telegram token | `Streamlit đã chạy` và trạng thái bot |
| 6 | Mở tunnel Cloudflare | Link `https://....trycloudflare.com` |
| 7 | Tùy chọn gửi link qua Telegram | Chỉ chạy nếu chủ động muốn gửi link |
| 8 | Xem tiến trình và log | Dùng khi cần xử lý lỗi |
| 9 | Dừng các tiến trình | Chỉ chạy lúc kết thúc buổi demo |

Mở link cell 6 rồi đăng nhập bằng tài khoản đã cấu hình. Link cũng được ghi tại `/kaggle/working/UI_URL.txt`. Giữ phiên notebook hoạt động; khi kernel/tunnel dừng, link hết hiệu lực. Tạo lại tunnel có thể sinh link khác, không dùng URL cũ.

### Bước 4 Dừng và khởi động lại

- Kết thúc: chạy cell 9.
- Chỉ cần tunnel mới, Streamlit vẫn sống: chạy lại cell 6 và dùng link mới.
- Streamlit dừng: xem cell 8/log, xử lý nguyên nhân rồi chạy lại cell 5–6.
- Muốn làm lại toàn bộ hoặc dùng source mới: dừng cell 9, cập nhật Dataset/Input rồi chạy 1–6. **Cell 1 xóa bản làm việc trước khi chép lại source; dữ liệu/thao tác demo trong phiên cũ sẽ mất.**

Log nằm trong `/kaggle/working/logs/`: `streamlit.log`, `scheduler.log`, `cloudflared.log`. Không chạy đồng thời hai scheduler dùng cùng token Telegram trên laptop và Kaggle.

## 4. Xử lý lỗi mở UI

| Hiện tượng | Cách xử lý |
| --- | --- |
| `py -3.13` không tìm thấy Python | Cài Python 3.13 hoặc dùng đường dẫn đúng đến Python đã cài |
| Thiếu thư viện hoặc lỗi import trên laptop | Dùng đúng `.venv\Scripts\python.exe` và kiểm tra output cài requirements; native Windows chưa tương đương môi trường Linux đã khóa |
| Cổng 8501 đang được dùng | Dừng phiên cũ hoặc đổi `--server.port`, sau đó mở đúng URL/cổng mới |
| Tạo demo báo chỉ cho phép `APP_MODE=demo` | Kiểm tra `.env` và biến môi trường đang ghi đè; chạy lại tiến trình sau khi sửa |
| Login không vào được | Kiểm tra JSON `AUTH_USERS`, vai trò, hash; đăng nhập bằng mật khẩu gốc, không phải hash |
| Kaggle cell 1 không tìm thấy source | Add Input đúng Dataset và kiểm tra có file đã giải nén `src/cli.py` |
| Kaggle cell 3 báo thiếu `AUTH_USERS` | Thêm Secret và bật quyền cho chính notebook này; chạy lại cấu hình/dịch vụ |
| Link tunnel lỗi hoặc hết hạn | Kiểm tra cell 8; chưa dừng thì mở lại tunnel, đã dừng thì khởi động lại dịch vụ |
| Chat báo chưa cấu hình | Thiếu key LLM hoặc provider cấu hình sai; các thao tác UI bằng code vẫn có thể sử dụng |
| Không có bảng đánh giá | Thiếu file trong `RESULTS_DIR`; không cần chạy full chỉ để mở trang tồn kho/đơn hàng |
| Đơn cũ/không tạo thêm được | Kiểm tra đơn mở và lịch sử job; không xóa dữ liệu hoặc bấm chạy lặp để vượt guardrail |

## 5. Kiểm thử và kết quả

Đóng gói source trên laptop, thực thi tests/thực nghiệm trên Kaggle. Dùng credentials Kaggle riêng và giữ ngoài repo:

```powershell
python kaggle/build_kernel.py --mode tests --user YOUR_KAGGLE_USERNAME
python -m kaggle kernels push -p kaggle/kernel
python -m kaggle kernels status YOUR_KAGGLE_USERNAME/inventory-agent-forecasting
python -m kaggle kernels output YOUR_KAGGLE_USERNAME/inventory-agent-forecasting -p kaggle/output
```

Chỉ kết luận test đạt khi `STATUS.txt` ghi `pytest_exit_code=0`, JUnit không có failures/errors và log thuộc cùng phiên. Trạng thái kernel `COMPLETE` một mình chưa đủ để kết luận.

| Chế độ | Mục đích |
| --- | --- |
| `tests` | Pytest với LLM offline xác định |
| `quick` | Tests và thực nghiệm rút gọn |
| `full` | Tests, backtest, mô phỏng, đánh giá và benchmark |
| `benchmark` | Đo tính mới so với tái sử dụng dự báo cùng đầu vào |
| `llm` | DeepSeek/Jev thật, cần Secrets, thiếu key thì dừng |
| `ui` | Script UI qua tunnel; notebook web vẫn là cách mở tương tác ở mục 3 |
| `inv-dev` | Phát triển và thử chính sách tồn kho |
| `inv-final` | Đánh giá bộ seed cuối sau khi chốt tiêu chí; không dùng để tinh chỉnh |

Mốc kiểm chứng trước lần tổ chức tài liệu này: kernel `inventory-agent-production-tests/13` có **158 passed, 1 skipped**, mã thoát 0. Benchmark `inventory-agent-production-performance/7` trên 150 SKU ghi nhận khoảng **665 lần** cho đọc lại dự báo không đổi đầu vào, với kết quả cache khớp hoàn toàn. Đây không phải tăng tốc toàn hệ thống hoặc độ chính xác dự báo tăng 200 lần.

Lần `full` ở `inventory-agent-production-validation/1` dùng dữ liệu synthetic: giai đoạn giữ riêng 04/05–26/10/2026 có WAPE MA4 **0,3159**, mô hình chọn **0,2584**, cải thiện **18,18%**. Bộ kịch bản cơ bản offline đạt 10/10; bộ mở rộng 70 nhiệm vụ offline đạt 52,86%. Không dùng các kết quả offline này để kết luận chất lượng LLM thật. Kết quả mùa Tết lấy từ giai đoạn chọn mô hình, chưa là đánh giá Tết độc lập.

Các file dashboard nằm tại `docs/report/results/`; báo cáo đầy đủ được sinh thành `REPORT.md` trong thư mục output. Log/JUnit/manifest nguồn của các lần kiểm chứng đã tải nằm trong `kaggle/production-output-*`, `kaggle/production-validation-*` và `kaggle/production-release/`; đây là artifact local, không phải mọi file đều được đưa vào Git.

Chính sách tồn kho chưa đạt đồng đều mọi ngân sách. Lần `inv-final` ngày 30/11/2026 với seed 101–103 đã có kết luận tổng thể **không đạt**. Không chạy lại các seed đã xem để tối ưu rồi công bố như đánh giá mới; cần dữ liệu chưa xem. Xem thêm [giới hạn kiến trúc và kiểm chứng](docs/ARCHITECTURE.md#10-kiểm-chứng-và-giới-hạn).

## 6. Triển khai máy chủ

`docker compose up` là luồng máy chủ HTTPS, không phải lệnh mở localhost của mục laptop. Cần Docker Compose, tên miền trỏ về máy chủ, tài khoản `AUTH_USERS`, quyền volume và cấu hình Secrets.

1. Sao chép `.env.example` thành `.env` nếu chưa có; đặt `APP_MODE=production`, `DOMAIN` thật và DB riêng.
2. Tạo hash/tài khoản trước khi chia sẻ UI. Có thể build image và chạy CLI hash trong container:

```bash
docker build -t inventory-agent:release .
docker run --rm -it inventory-agent:release python -m src.cli password-hash
```

3. Điền `AUTH_USERS` trong `.env` bằng JSON bọc nháy đơn như mục laptop; cấu hình Telegram nếu gửi thật.
4. Chạy `docker compose up --build -d`. Init chỉ tạo schema trống, không tự tạo dữ liệu demo.
5. Mở `https://DOMAIN`, API docs tại `https://DOMAIN/api/docs`; nhập CSV theo [hướng dẫn UI](docs/UI_GUIDE.md#7-nhập-csv).

Không publish trực tiếp cổng API/dashboard khi dùng cấu hình tin proxy headers hiện tại. Phạm vi là một máy chủ với SQLite local, không nhiều máy cùng ghi ổ mạng. Trước đơn thật cần xác thực staging, kênh Telegram và pilot dữ liệu cửa hàng.

Scheduler backup mỗi ngày 03:00 vào `data/backups`. Cần sao chép ra nơi độc lập với máy chủ và chốt chính sách lưu giữ. Backup/restore thủ công trên máy chủ:

```bash
python -m src.cli backup /backup/inventory-YYYYMMDD.db
python -m src.cli restore /backup/inventory-YYYYMMDD.db /restore/inventory.db
```

Giữ manifest `.db.json` đi cùng backup. Restore chỉ ghi file mới; dừng các tiến trình ghi và kiểm tra bản khôi phục trước khi đổi DB sử dụng. Không hạ code cũ vào DB có schema mới hơn. Chi tiết các thành phần và lịch chạy nằm trong [kiến trúc hệ thống](docs/ARCHITECTURE.md).

## 7. Kết quả thực nghiệm

Xem [báo cáo thực nghiệm](docs/report/results/REPORT.md) để biết
dữ liệu mô phỏng, phương pháp đánh giá và các kết quả đã đo.