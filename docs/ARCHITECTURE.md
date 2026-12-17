# Kiến trúc hệ thống dự báo nhu cầu và bổ sung hàng

Hệ thống hỗ trợ một cửa hàng bán lẻ dự báo nhu cầu, lập đơn mua, xin duyệt và ghi nhận hàng về. Phạm vi triển khai hiện tại là **một cửa hàng, một kho, một máy chủ**, sử dụng SQLite trên ổ đĩa cục bộ, CSV chuẩn hóa làm đầu vào và Telegram làm kênh gửi đơn thật.

- Mở ứng dụng: [README](../README.md).
- Chức năng và thao tác giao diện: [Hướng dẫn UI](UI_GUIDE.md).
- Bộ dữ liệu và baseline: [DATASET.md](DATASET.md).
- Lệnh tái lập và artifact: [REPRODUCIBILITY.md](REPRODUCIBILITY.md).
- Thiết kế đề tài và các kịch bản nghiệp vụ ban đầu: [plan.md](../plan.md).

## 1. Nguyên tắc thiết kế

1. **Code tính số liệu.** Dự báo, tồn kho an toàn, lượng đặt và ngân sách được tính bằng Python; LLM không tự quyết định các con số này.
2. **LLM điều phối và giải thích.** Agent hiểu yêu cầu, chọn công cụ và trả lời tiếng Việt dựa trên dữ liệu công cụ.
3. **Con người duyệt trước khi gửi.** Agent không có công cụ duyệt đơn. Các yêu cầu sửa, gửi hoặc nhập kho qua chat chỉ tạo phiếu chờ xác nhận.
4. **Một lớp nghiệp vụ chung.** Dashboard, API, Telegram, workflow và scheduler gọi `InventoryService`, tránh mỗi kênh có một cách tính khác nhau.
5. **Thao tác có dấu vết.** Đơn hàng, thay đổi số lượng, lần gửi, phiếu nhận và lời gọi công cụ có dữ liệu lịch sử để đối soát.

## 2. Các thành phần và quan hệ

```mermaid
flowchart TD
    CSV[CSV bán hàng và tồn kho] --> ETL[Kiểm tra và đồng bộ dữ liệu]
    ETL --> DB[(SQLite)]
    WEB[Dashboard Streamlit] --> AUTH[Xác thực và phân quyền]
    API[FastAPI] --> AUTH
    AUTH --> SVC[InventoryService]
    TG[Telegram và ID được cấp quyền] --> SVC
    JOB[Workflow và scheduler] --> SVC
    AUTH --> AGENT[InventoryAgent]
    TG --> AGENT
    JOB --> AGENT
    AGENT <--> LLM[DeepSeek hoặc Claude]
    AGENT --> TOOLS[AgentToolkit.dispatch]
    TOOLS --> SVC
    TOOLS --> JEV[Jev cảnh báo bổ sung]
    SVC --> FC[Dự báo nhu cầu]
    SVC --> INV[Chính sách tồn kho]
    SVC --> PO[Tạo và kiểm tra đơn mua]
    SVC <--> DB
    SVC --> SEND[Gửi Telegram hoặc xuất file]
    SVC --> AUDIT[Nhật ký và sự kiện]
    AUDIT --> DB
```

Dashboard gọi lớp nghiệp vụ trực tiếp trong tiến trình Streamlit; **không cần bật FastAPI để mở UI**. API là một cổng truy cập khác cho tích hợp. SQLite được dùng chung qua file, nhưng mỗi request/thao tác có kết nối và ranh giới giao dịch riêng; không cache toàn cục một service đang giữ kết nối ghi.

### Các thư mục chính

| Vị trí | Trách nhiệm |
| --- | --- |
| [src/service.py](../src/service.py) | Nghiệp vụ chung, kiểm tra đơn, ngân sách, duyệt/gửi/nhận, phiếu xác nhận và audit |
| [src/auth.py](../src/auth.py) | Kiểm tra mật khẩu, vai trò, phiên đăng nhập và giới hạn số yêu cầu |
| [src/etl/](../src/etl/) | Đọc CSV, kiểm tra schema/dòng dữ liệu, đồng bộ; lịch Việt Nam và dữ liệu mô phỏng |
| [src/forecasting/](../src/forecasting/) | Tiền xử lý, phân nhóm SKU, mô hình, backtest, chọn mô hình và khoảng dự báo |
| [src/inventory/](../src/inventory/) | Lead time hiệu lực, safety stock, điểm đặt hàng và mức tồn mục tiêu |
| [src/po_builder/](../src/po_builder/) | Quy cách thùng, MOQ, hạn dùng, giới hạn số lượng, ưu tiên ngân sách, nhóm đơn theo NCC |
| [src/agent/](../src/agent/) | Prompt, vòng lặp gọi công cụ, adapter LLM, Jev và guardrail |
| [src/db/](../src/db/) | Kết nối, schema, chỉ mục, migration và nạp bảng |
| [src/notify/](../src/notify/) | Telegram, kiểm tra ID người thao tác, nút bấm và kênh console cho demo |
| [src/api/](../src/api/) | API HTTP có xác thực và kiểm tra quyền |
| [dashboard/app.py](../dashboard/app.py) | Các màn hình Streamlit |
| [src/workflows.py](../src/workflows.py), [src/scheduler.py](../src/scheduler.py) | Quy trình tuần, cảnh báo ngày, lịch chạy và backup |
| [src/operations.py](../src/operations.py) | Backup, checksum và khôi phục vào file DB mới |
| [src/simulation/](../src/simulation/), [src/experiments/](../src/experiments/) | Mô phỏng tồn kho và đánh giá bằng dữ liệu giữ riêng |
| [tests/](../tests/), [kaggle/](../kaggle/) | Unit/property test, đóng gói và thực thi trên Kaggle |

## 3. Luồng dữ liệu và dự báo

### Nhập dữ liệu

Danh mục hàng, NCC và quan hệ hàng–NCC được nhập trước; sau đó là bán hàng và snapshot tồn kho. CSV được kiểm tra SKU, khóa, ngày, giá trị số và các cột được phép trước khi áp dụng thay đổi của file.

- `sales.id` là mã giao dịch nguồn ổn định. Bảng `source_sales` ánh xạ mã này sang bản ghi nội bộ để nhập lại không nhân đôi doanh số và vẫn nhận được sửa muộn.
- `on_hand` là tồn thực tế do nguồn CSV/kiểm đếm cung cấp. Người nhập phải bảo đảm snapshot đã bao gồm các lần nhập hàng trước thời điểm kiểm đếm.
- `on_order` do hệ thống tính từ PO đã gửi và lượng còn chưa nhận; CSV không được tự ghi lượng đang về khác 0.
- Dữ liệu trả hàng âm chưa nằm trong luồng CSV hiện tại. Chi tiết schema và lỗi nhập nằm trong [hướng dẫn UI](UI_GUIDE.md#7-nhập-csv).

### Tạo dự báo

1. Gom dữ liệu bán theo ngày/tuần, xử lý ngoại lệ và hiệu chỉnh nhu cầu bị che bởi hết hàng.
2. Phân nhóm ABC và kiểu nhu cầu, ví dụ nhu cầu đều, thất thường, gián đoạn hoặc mùa Tết.
3. Chọn mô hình theo nhóm nhu cầu. Các mô hình có MA4, seasonal naive, SES, Croston-SBA, TSB, AutoETS, AutoARIMA, LightGBM và ensemble.
4. Lưu dự báo theo SKU, tuần, mô hình và khoảng dự báo; lưu phân nhóm của lần chạy để dùng nhất quán khi lập kế hoạch.

Mặc định dự báo 8 tuần. Cache chỉ tái sử dụng khi fingerprint đầu vào khớp: mốc dữ liệu, số tuần, phiên bản dữ liệu, lựa chọn mô hình, mã dự báo và phiên bản thư viện. Các thay đổi liên quan tăng bộ đếm `data_revisions`. Biểu đồ lịch sử cũng dùng revision để tránh giữ dữ liệu cũ sau khi sửa CSV cùng ngày.

## 4. Tính tồn kho và lập đơn

Chính sách chính là xem xét định kỳ và đặt lên mức mục tiêu `(R,S)`:

```text
IP = tồn hiện tại + đang về − đã giữ chỗ
S  = nhu cầu dự báo trong thời gian giao hàng và chu kỳ đặt + tồn an toàn
Q  = max(0, S − IP)
```

Lead time có thể được nâng lên theo lịch sử giao thực tế khi đủ dữ liệu và thực tế dài hơn khai báo. PO builder áp quy cách thùng, MOQ, hạn dùng, giới hạn số lượng và ngân sách; ưu tiên nhóm A và hàng có nguy cơ thiếu. EOQ có helper tham khảo nhưng không phải luồng quyết định lượng mua chính.

Ngân sách được giữ chỗ cho các đơn chưa hủy trong cùng tuần nghiệp vụ, tính xuyên các `plan_id`. Hệ thống chặn tạo đợt mới khi còn đơn nháp/chờ duyệt/đã duyệt chưa xử lý. SKU không đặt được do giới hạn nhỏ hơn một thùng được báo riêng, không tự nới giới hạn.

### Trạng thái đơn mua

```mermaid
stateDiagram-v2
    [*] --> draft: Tạo đơn
    draft --> pending_approval: Yêu cầu duyệt
    draft --> approved: Quản lý duyệt
    pending_approval --> approved: Quản lý duyệt
    draft --> cancelled: Từ chối
    pending_approval --> cancelled: Từ chối
    approved --> cancelled: Từ chối khi chưa gửi
    approved --> sent: Kênh gửi chấp nhận hoặc đối soát đã gửi
    sent --> sent: Nhận một phần
    sent --> received: Nhận đủ
```

`exported`, `sending`, `unknown` và `failed` là trạng thái **lần gửi trong `dispatches`**, không phải các trạng thái PO mới. Chỉ xuất TXT thì PO vẫn `approved`. Telegram chấp nhận thông điệp chưa đồng nghĩa NCC đã đọc.

## 5. Giao dịch và chống xử lý trùng

| Tình huống | Cách kiểm soát |
| --- | --- |
| Sửa/duyệt cùng lúc | Transaction `BEGIN IMMEDIATE`, trạng thái và phiên bản đơn được kiểm tra |
| Duyệt nội dung cũ | Production yêu cầu đúng `expected_version` đã xem |
| Gửi trùng | Lưu lần gửi theo PO trước khi gọi dịch vụ; chặn khi đang gửi/đã gửi/chưa rõ kết quả |
| Timeout sau gửi | Giữ trạng thái cần đối soát; không tự gửi lại trường hợp chưa rõ |
| Nhận hàng nhiều lần | `receipt_id` gắn nội dung; request lặp không tăng tồn lần nữa |
| Nhận thiếu | Giữ phần còn thiếu trong `on_order`, PO còn `sent` cho đến khi nhận đủ |
| Phiếu chat cũ | Kiểm tra trạng thái, phiên bản, thời hạn và giới hạn tại lúc xác nhận |
| Chạy lại workflow | Bảng `jobs` giữ khóa lần chạy và kết quả; khóa đã hoàn thành trả kết quả lưu sẵn |
| Telegram gửi lại update | `telegram_updates` chống xử lý lại qua các lần restart |

Giao dịch CSDL không thể bao trùm Telegram. Vì vậy trạng thái chưa rõ kết quả là một phần của thiết kế, cần quản lý kiểm tra với NCC. Đối soát `sending` bị chặn trong 5 phút đầu để tránh can thiệp khi yêu cầu còn đang chờ phản hồi.

## 6. Dữ liệu lưu trữ

| Nhóm | Bảng chính |
| --- | --- |
| Danh mục và lịch sử | `products`, `suppliers`, `supplier_products`, `sales`, `inventory_snapshots`, `deliveries`, `calendar_events` |
| Dự báo và kế hoạch | `forecast_runs`, `forecasts`, `forecast_classes`, `model_selection`, `reorder_plans`, `data_revisions` |
| Đơn và giao nhận | `purchase_orders`, `po_lines`, `dispatches`, `receipts`, `inventory_events` |
| Phê duyệt và truy vết | `pending_actions`, `po_events`, `agent_logs`, `approval_batches` |
| Vận hành | `app_config`, `jobs`, `source_sales`, `sync_runs`, `telegram_updates`, `text_checks` |

Schema hiện dùng `PRAGMA user_version=4`. Phiên bản/quy cách thùng/đơn vị của đơn được lưu để đối chiếu khi danh mục thay đổi. Production tạo snapshot ngày vận hành khi ghi nhận giao nhận, không sửa ngược snapshot lịch sử. Backup lưu DB và manifest checksum; restore kiểm tra toàn vẹn và chỉ ghi file mới.

## 7. Xác thực và vai trò

Dashboard và API dùng tài khoản trong `AUTH_USERS`. Mật khẩu được lưu dạng PBKDF2-SHA256 với salt; không cấp quyền dựa vào tên tự khai qua `X-User`. Dashboard giữ phiên tối đa một giờ, kiểm tra lại tài khoản/hash và vai trò khi sử dụng.

| Vai trò | Quyền nghiệp vụ |
| --- | --- |
| `viewer` | Đọc dữ liệu |
| `buyer` | Đọc, sửa đơn trước duyệt, chat, chạy quy trình |
| `warehouse` | Đọc và nhận hàng |
| `manager` | Các quyền trên, duyệt/từ chối, gửi, đối soát và cấu hình |

Ma trận này áp dụng cho dashboard/API. Telegram xác thực bằng **ID số được cấp quyền**, không có đủ bốn vai trò như dashboard; chỉ thêm người được phép thao tác vào danh sách bot. Jev chỉ cảnh báo, không thay việc cấp quyền hoặc xác nhận của con người.

Các API chính nằm trong [src/api/main.py](../src/api/main.py): đọc tồn/dự báo/PO; sửa, duyệt, từ chối, gửi, nhận PO; chat; chạy job. `/health` kiểm tra tiến trình, `/ready` cần quyền đọc và trả thông tin CSDL/độ mới dữ liệu. API chat trả phiếu; không có endpoint cho agent tự xác nhận phiếu.

## 8. Thời gian và cấu hình

- Production dùng ngày vận hành theo `Asia/Ho_Chi_Minh`; `as_of` phản ánh ngày bán cuối đã có dữ liệu.
- Demo/tái hiện thực nghiệm có thể dùng ngày mô phỏng dựa trên dữ liệu. Không diễn giải ngày giao của demo thành lịch giao thực tế hôm nay.
- Dữ liệu bán cũ quá 2 ngày chặn lập/duyệt/gửi đơn mới trong production. Ngưỡng này là mặc định trong code, không phải trường chỉnh ở UI hiện tại.
- Biến môi trường có ưu tiên hơn `.env`; các tham số chính sách đã lưu trong `app_config` được áp dụng khi service đọc cấu hình.
- Secret nằm trong `.env` riêng hoặc Kaggle Secrets. Chỉ `.env.example` được đóng gói làm mẫu.

## 9. Các môi trường chạy

| Môi trường | Thành phần cần chạy | Địa chỉ truy cập |
| --- | --- | --- |
| Laptop mở demo | Streamlit; CLI khởi tạo dữ liệu/chạy tuần trước đó | `http://localhost:8501` |
| Kaggle notebook UI | Streamlit, Cloudflare tunnel; scheduler nếu có Telegram token | URL `trycloudflare.com` theo phiên |
| Máy chủ Docker | Init schema, API, dashboard, scheduler, Caddy | HTTPS của `DOMAIN`; API dưới `/api` |

Compose chỉ công khai cổng 80/443 của proxy; API/dashboard nằm trong mạng Compose. Cấu hình tin proxy headers giả định API không bị publish trực tiếp. Các dịch vụ dùng volume `data/`; không nhân bản scheduler và không để nhiều máy cùng ghi file SQLite trên ổ mạng.

Scheduler theo múi giờ Việt Nam: chạy tuần thứ Hai 06:00, cảnh báo ngày 07:00 và backup 03:00. Backup mặc định cùng máy; cần nơi lưu độc lập để bảo vệ trước mất máy. Laptop chỉ mở UI không cần chạy scheduler.

## 10. Kiểm chứng và giới hạn

Các mốc test và thực nghiệm trong báo cáo được lưu từ Kaggle. Bộ test gồm nghiệp vụ, quyền hạn, API, Streamlit AppTest và property/stateful test cho các bất biến tiền/tồn, CSV, concurrency, cache và phục hồi. Có thể [chạy pytest offline trên checkout](../CONTRIBUTING.md) để kiểm tra thay đổi; kết quả mới không thay cho artifact lịch sử.

Đọc [báo cáo thực nghiệm](report/results/REPORT.md) và các artifact của cùng lần chạy; [REPRODUCIBILITY.md](REPRODUCIBILITY.md) ghi lệnh, định danh và ý nghĩa đầu ra. Tham số/ground truth/split nằm trong [DATASET.md](DATASET.md). Kết quả synthetic, agent offline và benchmark cache có phạm vi khác nhau; số test đạt không thay kiểm chứng LLM thật hoặc pilot cửa hàng. Benchmark tái sử dụng dự báo không chứng minh mọi thao tác nhanh hơn cùng tỷ lệ.

Lần `inv-final` đã chốt ngày 30/11/2026 dùng seed 101–103 có kết luận tổng thể **không đạt**; không chạy lại/tinh chỉnh theo các seed này. Tiêu chí chốt yêu cầu giảm hết hàng so với mốc chính, fill rate A tối thiểu 95% và giảm ngày tồn ở cả ngân sách theo công thức và không giới hạn. Cần dữ liệu chưa xem để đánh giá thay đổi chính sách tiếp theo.

Các giới hạn vận hành còn phải xác thực gồm staging Docker/HTTPS, kênh Telegram thật, chất lượng LLM hiện tại, CSV cửa hàng và backup ngoài máy. Hệ thống chưa phải ERP nhiều kho, chưa có connector POS trực tiếp hoặc luồng trả hàng đầy đủ. Không có cơ chế tự sửa source khi file chương trình bị xóa; cần khôi phục gói source đã lưu và DB từ backup riêng.
