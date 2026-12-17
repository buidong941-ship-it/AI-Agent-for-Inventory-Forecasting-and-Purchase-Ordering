# AI Agent dự báo nhu cầu và bổ sung hàng

Dashboard Streamlit cho người mua hàng, quản lý và thủ kho của một cửa hàng bán lẻ. Chọn một mặt hàng để xem khi nào có nguy cơ thiếu, đối chiếu dự báo với lượng đang về, rồi mở đơn mua để biết **vì sao hệ thống đề xuất từng thùng hàng**. Agent giải thích và gọi công cụ; code tính số lượng. Quản lý duyệt và gửi đơn ở hai bước riêng.

[**Mở demo trên máy cá nhân**](#2-mở-ui-trên-laptop) · [**Đi theo một đơn trên giao diện**](docs/UI_GUIDE.md#3-luồng-sử-dụng-hằng-ngày) · [**Đọc báo cáo kỹ thuật**](docs/BAO_CAO.md)

**Kết quả đáng chú ý:** trên dữ liệu mô phỏng 150 SKU, sai số dự báo WAPE giảm từ 31,59% xuống 25,84% so với trung bình trượt bốn tuần. Chính sách mua mới giảm thiếu hàng ở ngân sách 215 triệu đồng/tuần nhưng không thắng ở mọi ngân sách. Bộ agent theo luật đạt 37/70 nhiệm vụ mở rộng; đây không phải kết quả của LLM thật. [Báo cáo](docs/BAO_CAO.md) dẫn tới các CSV và giải thích từng phép so sánh.

### Hai màn hình trong một vòng mua hàng

| 1. Quét nhanh các việc cần xử lý | 2. Theo dõi đơn mua qua từng bước |
| --- | --- |
| [![Tổng quan Inventory Ops: thanh bên theo vai trò, danh sách việc ưu tiên theo hàng và bộ lọc tồn kho](docs/media/inventory-overview.webp)](docs/media/inventory-overview.webp) | [![Chi tiết đơn chờ duyệt: luồng từ lập đơn đến nhận đủ và bảng dòng hàng](docs/media/inventory-purchase-order.webp)](docs/media/inventory-purchase-order.webp) |

Bấm từng ảnh để xem kích thước gốc. Ảnh chụp từ dashboard với **30 SKU mô phỏng (seed 42)**, không phải số liệu cửa hàng thật hay bộ 150 SKU trong báo cáo.

Dashboard dùng phông hệ thống, vạch chia và nút gọn màu than cho thao tác chính. Mục ưu tiên trình bày theo từng hàng, để tình trạng và thao tác tương ứng nằm cạnh nhau. Tham khảo cách tách [tồn hiện có và hàng đang về trong Shopify](https://help.shopify.com/en/manual/inventory-and-locations/fundamentals/inventory-states) và cách [lọc đơn theo trạng thái](https://help.shopify.com/en/manual/fulfillment/managing-orders/viewing-orders/filtering-orders). Thanh tiến trình ở đây biểu diễn **đơn mua của cửa hàng gửi nhà cung cấp**, không phải đơn bán cho khách.

## 1. Đọc tài liệu nào

| Nhu cầu | Tài liệu |
| --- | --- |
| Bài toán, phương pháp, kết quả và giới hạn | [Báo cáo kỹ thuật](docs/BAO_CAO.md) · [Bảng thực nghiệm do pipeline sinh](docs/report/results/REPORT.md) |
| Thành phần, luồng xử lý, dữ liệu và bảo vệ nghiệp vụ | [Kiến trúc hệ thống](docs/ARCHITECTURE.md) |
| Chức năng và cách thao tác từng màn hình | [Hướng dẫn UI](docs/UI_GUIDE.md) |
| Kiểm chứng lượng mua, nguồn dự báo và trạng thái của cùng một PO | [Theo dấu một quyết định](docs/DECISION_TRACE.md) |
| Nguồn dữ liệu, seed, ground truth và cách chia tập | [Dữ liệu thực nghiệm](docs/DATASET.md) |
| Lệnh tái lập từng phép đo và lấy bằng chứng | [Tái lập kết quả](docs/REPRODUCIBILITY.md) |
| Tự mở UI trên laptop | [Mục 2](#2-mở-ui-trên-laptop) |
| Tự mở UI trên Kaggle | [Mục 3](#3-mở-ui-trên-kaggle) |
| Cách kiểm thử và phạm vi kết quả | [Mục 5](#5-kiểm-thử-và-kết-quả) |
| Thiết kế đề tài ban đầu | [plan.md](plan.md) |

Nếu đã được cung cấp link dashboard, chỉ cần mở link và đăng nhập bằng tài khoản của người vận hành. Không có URL demo thường trực trong repo. Link Cloudflare của Kaggle chỉ tồn tại trong phiên đang chạy.

### 1.1 Lấy mã nguồn

```powershell
git clone --branch main https://github.com/buidong941-ship-it/AI-Agent-for-Inventory-Forecasting-and-Purchase-Ordering.git inventory-agent
Set-Location inventory-agent
git rev-parse HEAD
```

Các lệnh tiếp theo chạy ở root repository, nơi có `src/`, `dashboard/` và `requirements.txt`. Nếu repo yêu cầu quyền truy cập, dùng tài khoản được cấp quyền đọc; không đặt token trong URL clone hoặc cell notebook.

`main` có thể thay đổi. Ghi Git SHA của bản đang chạy và đối chiếu payload SHA trong artifact khi tái lập số báo cáo. Các mốc đo gắn với snapshot cụ thể, không phải mọi commit trên `main`; xem [cách lấy đúng source và artifact](docs/REPRODUCIBILITY.md#7-tải-đúng-artifact-lịch-sử).

### 1.2 Model và nơi thực thi

Các giá trị model dưới đây là mặc định trong source/[.env.example](.env.example). Model thực sự đã phản hồi cần được ghi nhận từ lần chạy, không suy ra chỉ từ tên cấu hình.

| Thành phần | Model hoặc phương pháp | Cấu hình | Thực thi |
| --- | --- | --- | --- |
| Dự báo | MA4, seasonal naive, SES, Croston-SBA, TSB, AutoETS, AutoARIMA, LightGBM, ensemble | Chọn theo nhóm nhu cầu, xem `summary.json → model_selection` | Python/CPU tại máy chạy ứng dụng hoặc Kaggle |
| Hiểu yêu cầu và gọi tool | DeepSeek, mặc định `deepseek-flash` | `DEEPSEEK_API_KEY`, `DEEPSEEK_BASE_URL`, `DEEPSEEK_MODEL` | API |
| Provider LLM tùy chọn | Claude, mặc định `claude-opus-5-5` | `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, `AGENT_EFFORT` | API |
| Cảnh báo bổ sung | TypeSafe Jev, mặc định `jev-1.14.0` | `TYPESAFE_API_KEY`, `JEV_MODEL` | API; không tự cấp quyền ghi |
| Kiểm thử offline | `RuleBasedLLM`, giả lập theo luật | `LLM_PROVIDER=offline` | Local trong tiến trình test, không phải LLM thật |
| Lượng đặt và kiểm tra đơn | Safety stock, `(R,S)`, quy cách, MOQ, hạn dùng, ngân sách | Cấu hình nghiệp vụ và danh mục NCC | Code, không giao phép tính cho LLM |

`LLM_PROVIDER=auto` chọn provider theo key có sẵn: DeepSeek trước, rồi Claude khi không có key DeepSeek. Đây không phải cơ chế tự chuyển từ API DeepSeek bị lỗi sang Claude trong cùng lượt. Thiếu/lỗi LLM có luồng dự phòng bằng code; không tự chuyển sang bộ giả lập offline.

Không cần tải trọng số LLM từ Hugging Face. LightGBM/thống kê được fit từ dữ liệu; key LLM chỉ cần cho chat/đánh giá LLM thật. Internet cần cho cài dependencies, API và tunnel Kaggle.

### 1.3 Môi trường đã ghi nhận

| Nội dung | Bằng chứng hoặc điều kiện |
| --- | --- |
| Python đã đo | 3.13.18, trong `environment.json` của tests/13 và benchmark/7 |
| Nền tảng đã đo | Linux x86-64, kernel `6.18.55+`, glibc 2.39 |
| Thư viện chính đã đo | NumPy 2.1.3, pandas 2.3.3, LightGBM 4.6.0, statsforecast 2.1.1; chi tiết ở `requirements-tested.txt` và [requirements.lock](requirements.lock) |
| GPU | Builder đặt `enable_gpu=false`; luồng dự báo hiện tại không yêu cầu GPU tự host |
| CPU và RAM của lần đo cũ | Artifact không ghi; chưa công bố cấu hình tối thiểu đã đo |
| Docker | Python/image và thư viện được khóa; giới hạn 2 GB mỗi container ứng dụng là cấu hình Compose, không phải kết luận RAM tối thiểu |
| Laptop Windows | Có hướng dẫn chạy native; chưa phải môi trường đã dùng cho số báo cáo |

### 1.4 Chọn đúng chế độ sử dụng

| Mục đích | Chế độ và điều kiện |
| --- | --- |
| UI demo không chat | `APP_MODE=demo`, tài khoản `AUTH_USERS`, không cần key LLM; để trống Telegram khi thử cô lập |
| UI có LLM thật | Thêm key DeepSeek hoặc Claude, Jev tùy chọn; giữ xác nhận của người dùng |
| Tests/full trên Kaggle | Template đặt demo/offline; unit tests không chứng minh chất lượng LLM thật |
| Benchmark cache | Dữ liệu seed 37 và DB mới, không gọi LLM; không dùng để đánh giá độ chính xác |
| Đánh giá `llm` | DeepSeek và Jev thật, cần cả hai Secrets; có gọi API provider |
| Dữ liệu vận hành thật | `APP_MODE=production`, đăng nhập, CSV mới và cấu hình NCC; không bật `DEMO_NO_AUTH=1` |

## 2. Mở UI trên laptop

**Demo không gọi dịch vụ ngoài:** dùng DB demo riêng, giữ đăng nhập, để trống khóa LLM và Telegram cả trong phiên PowerShell lẫn file cấu hình. Các bước dưới đây tạo dữ liệu và đơn mẫu trong DB đó. Không cần tạo tài khoản nhà cung cấp AI hoặc mở tunnel.

Hướng dẫn này dành cho **Windows PowerShell**, chạy demo trên máy cá nhân. UI truy cập tại `http://localhost:8501`, không cần tên miền hay FastAPI. Các mốc thực nghiệm được trích trong báo cáo đã chạy trên Kaggle.

### Bước 1 Chuẩn bị Python và thư mục

Cài Python 3.13 và mở PowerShell tại root repository đã lấy ở mục 1.1. Python 3.13 cùng dòng phiên bản với Dockerfile của dự án.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Các lệnh dùng trực tiếp Python trong `.venv`, không cần kích hoạt môi trường hoặc đổi execution policy của PowerShell. `requirements.lock` là bộ phiên bản đã ghi nhận trên Linux/Kaggle; môi trường Windows cài trực tiếp có thể khác bộ này. Dùng Docker khi cần bám bộ phiên bản triển khai đã khóa.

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
DEEPSEEK_API_KEY=
ANTHROPIC_API_KEY=
TYPESAFE_API_KEY=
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

### Một vòng demo sau khi đăng nhập

1. **Tổng quan tồn kho**: lọc trạng thái sắp hết hoặc tìm tên không dấu. Ghi một mã SKU trong bảng; bốn chỉ số phía trên vẫn là số toàn cửa hàng.
2. **Dự báo**: chọn SKU đó, xem lượng dự báo và khoảng 10–90% theo đơn vị của mặt hàng. Biểu đồ backtest trong tệp thực nghiệm tách khỏi dữ liệu cửa hàng.
3. **Đơn đặt hàng**: chọn PO chờ duyệt, mở **Vì sao đề xuất số lượng này?**; thử giảm một dòng từ ít nhất 2 thùng xuống 1 thùng, kiểm tra tổng tiền/lịch sử.
4. **Duyệt**, rồi **Gửi NCC** trong môi trường thử nghiệm. Duyệt chưa gửi; xuất TXT chưa xác nhận gửi thật; demo console có thể mô phỏng gửi.
5. **Nhận hàng**: nhập một phần theo đơn vị lẻ, kiểm tra phần còn thiếu vẫn đang về; lần sau nhận phần còn lại.

Không yêu cầu đúng một số tiền/mã PO cố định. Đối chiếu thay đổi trước/sau trên cùng PO/SKU. Các bước chi tiết, quyền và xử lý lỗi nằm trong [UI_GUIDE.md](docs/UI_GUIDE.md).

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

Để thử thay đổi ngay trên checkout, xem [hướng dẫn đóng góp và chạy pytest offline](CONTRIBUTING.md). Để tái lập các phép đo đã công bố, đóng gói source trên laptop và thực thi trên Kaggle. Dùng credentials Kaggle riêng và giữ ngoài repo; [mục chuẩn bị CLI](docs/REPRODUCIBILITY.md#2-chuẩn-bị-kaggle-cli-và-ghi-nhận-source) có bước nạp JSON credentials. Ví dụ chạy test cơ bản:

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

### Tái lập từng phép đo

| Muốn kiểm tra | Cấu hình/baseline | Hướng dẫn và file đọc |
| --- | --- | --- |
| Unit/property test | LLM offline, fixture có seed | [Lệnh tests](docs/REPRODUCIBILITY.md#3-chạy-unit-và-property-test); `STATUS.txt`, JUnit và log |
| WAPE và tồn kho | Full, 150 SKU, seed 42, giữ riêng 26 tuần; MA4 và các chính sách đối chứng | [Lệnh full](docs/REPRODUCIBILITY.md#4-tái-lập-wape-và-mô-phỏng-tồn-kho); `summary.json`, `backtest_overall.csv`, `simulation_results.csv` |
| Tốc độ cache | 150 SKU, seed 37, 3 lần tính mới/10 lần cache; không đổi đầu vào | [Lệnh benchmark](docs/REPRODUCIBILITY.md#5-tái-lập-benchmark-cache); `performance/performance.json` |
| Chất lượng LLM thật | DeepSeek/Jev, 3 lần lặp; không dùng điểm offline thay thế | [Lệnh llm và Secrets](docs/REPRODUCIBILITY.md#6-đánh-giá-llm-thật); `check_ai.txt`, `eval_metrics_*.csv`, trace |

### Các kết quả đã ghi nhận

Các mốc sau thuộc snapshot đã lưu, không phải chứng nhận cho mọi phiên bản của `main`. [Bảng artifact lịch sử](docs/REPRODUCIBILITY.md#1-các-snapshot-đã-có-bằng-chứng) ghi kernel/version và checksum tương ứng.

| Phép đo | Kết quả | Phạm vi |
| --- | --- | --- |
| Tests, kernel `inventory-agent-production-tests/13` | 158 passed, 1 skipped, mã thoát 0 | Có kiểm tra nghiệp vụ/property; một skip không chứng minh LLM thật đã được kiểm tra |
| Cache, kernel `inventory-agent-production-performance/7` | 7,6513 giây → 0,011508 giây, khoảng 665 lần, đầu ra khớp hoàn toàn | Tái sử dụng dự báo cùng đầu vào; không đại diện tăng tốc toàn hệ thống hoặc tăng độ chính xác |
| Full, kernel `inventory-agent-production-validation/1` | WAPE MA4 0,3159 → selected 0,2584, cải thiện 18,18% | Chuỗi synthetic đã hiệu chỉnh, giữ riêng 04/05–26/10/2026; bảng Tết vẫn thuộc phần chọn mô hình |
| Agent cơ bản offline | 10/10 kịch bản | Bộ giả lập, không phải LLM thật |
| Agent mở rộng offline | Task success 52,86% trên 70 nhiệm vụ | Lỗi phủ định/ngữ cảnh vẫn cần đọc trong trace |
| Mô phỏng ngân sách theo công thức | Hết hàng 36,88% → 5,87% so với `naive_last_week` | Một cửa sổ synthetic; không suy ra mọi ngân sách đều đạt |
| Mô phỏng không giới hạn ngân sách | Cách mới 2,22%, mốc chính 0,91% hết hàng | Chỉ số hết hàng vẫn kém mốc chính ở trường hợp này |

Mốc LLM version 7 trong bộ artifact đã lưu dừng vì thiếu Secrets, không phải kết quả đánh giá LLM thành công. Tình trạng phiên mới hơn phải được kiểm tra riêng. Không dùng kết quả offline để kết luận chất lượng LLM thật.

Các file dashboard nằm tại `docs/report/results/`; [REPORT.md](docs/report/results/REPORT.md) tổng hợp thực nghiệm đã sinh. Cách tải đúng version, ý nghĩa các file và kiểm checksum nằm trong [hướng dẫn lấy bằng chứng](docs/REPRODUCIBILITY.md#7-tải-đúng-artifact-lịch-sử). Các thư mục `kaggle/production-output-*`, `kaggle/production-validation-*` và `kaggle/production-release/` là artifact local, không mặc định có trong bản clone sạch.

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

Giữ manifest `.db.json` đi cùng backup. Restore chỉ ghi file mới; dừng các tiến trình ghi và kiểm tra bản khôi phục trước khi đổi DB sử dụng. Không hạ code cũ vào DB có schema mới hơn. Chi tiết các thành phần và lịch chạy nằm trong [kiến trúc hệ thống](docs/ARCHITECTURE.md). Dùng [runbook](docs/RUNBOOK.md) để phân biệt lỗi dịch vụ, dữ liệu cũ hoặc lần gửi chưa rõ và thử khôi phục vào DB mới.

## 7. Cấu trúc repository

```text
src/service.py       nghiệp vụ chung cho mọi kênh
src/agent/           vòng lặp LLM, công cụ, Jev và guardrail
src/etl/             CSV, lịch Việt Nam và generator synthetic
src/forecasting/     mô hình, phân nhóm và backtest
src/inventory/       chính sách tồn kho
src/po_builder/      ràng buộc và nhóm PO theo NCC
src/api/             API xác thực và phân quyền
src/notify/          Telegram và console demo
src/db/              schema và migration SQLite
src/simulation/      mô phỏng tồn kho
src/evaluation/      bộ nhiệm vụ và metric agent
src/experiments/     thực nghiệm và benchmark
dashboard/           giao diện Streamlit
tests/               unit, UI và property test
kaggle/              đóng gói và notebook UI
docs/                kiến trúc, dữ liệu, hướng dẫn và kết quả
```

## 8. Bàn giao và giới hạn

Người nhận nên có source/version rõ ràng, [cấu hình mẫu](.env.example), [kiến trúc](docs/ARCHITECTURE.md), [hướng dẫn UI](docs/UI_GUIDE.md), [mô tả dữ liệu](docs/DATASET.md) và [quy trình tái lập](docs/REPRODUCIBILITY.md). Nếu cung cấp artifact ngoài Git, ghi kernel/version, checksum và môi trường đi cùng, không gửi credentials.

Trước vận hành thật cần staging Docker/HTTPS, Telegram thử nghiệm, LLM thật, CSV cửa hàng và backup ngoài máy. Chưa hỗ trợ ERP nhiều kho, connector POS trực tiếp hoặc trả hàng đầy đủ. Gói source và backup dùng để khôi phục; không bảo đảm ứng dụng vẫn chạy khi xóa tùy ý các file chương trình.
