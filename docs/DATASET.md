# Dữ liệu đầu vào và bộ dữ liệu thực nghiệm

Tài liệu này phân biệt dữ liệu vận hành cửa hàng với các bộ synthetic dùng để demo, kiểm thử và đo kết quả. Cách nhập file nằm trong [hướng dẫn UI](UI_GUIDE.md#7-nhập-csv); cách chạy lại phép đo nằm trong [hướng dẫn tái lập](REPRODUCIBILITY.md).

## 1. Nguồn dữ liệu

| Nguồn | Mục đích | Điều cần giữ nguyên |
| --- | --- | --- |
| CSV của cửa hàng | Vận hành trên số liệu thực | Mã giao dịch, SKU/NCC, đơn vị, thời điểm kiểm đếm và tính đầy đủ của export |
| `src.etl.synthetic.generate` | Tạo dữ liệu mô phỏng cho demo/thực nghiệm | Phiên bản source, seed, số SKU, khoảng ngày và tham số generator |
| File trong `docs/report/results/` | Bảng/biểu đồ cho màn hình đánh giá | Nguồn gốc lần chạy và cấu hình; đây không phải dữ liệu cửa hàng đang vận hành |
| Artifact Kaggle | Lưu kết quả, môi trường và bằng chứng kiểm thử | Đúng kernel/version, checksum và các file cùng lần chạy |

Repo không cung cấp một bộ giao dịch thật đã xác minh. Các tên hàng/NCC trong demo không chứng minh có giao dịch với doanh nghiệp tương ứng. Dùng dữ liệu thật cần được người quản lý kiểm tra trước khi nhập và không đưa credentials hoặc dữ liệu riêng tư vào gói source công khai.

## 2. Các bộ mô phỏng đang dùng

Generator nằm trong [src/etl/synthetic.py](../src/etl/synthetic.py). Mặc định: 150 SKU, từ `2023-01-02` đến hết `2026-11-01`, seed `42`.

| Luồng | Quy mô và seed | Nơi quyết định tham số |
| --- | --- | --- |
| Demo CLI `init-demo` | Mặc định 150 SKU, seed 42, khoảng ngày mặc định | `src/cli.py`; chỉ có tùy chọn số SKU, không có cờ đổi seed của lệnh này |
| `run_all` chế độ full | Mặc định 150 SKU, seed 42, khoảng ngày mặc định | `src/experiments/run_all.py` gọi generator |
| Benchmark cache | 150 SKU, seed 37, khoảng ngày mặc định | `src/experiments/production_check.py` |
| 10 kịch bản và bộ nhiệm vụ agent | DB nền mặc định 60 SKU, seed 1, kết thúc `2026-11-01` | `src/agent/scenarios.py`; bộ nhiệm vụ trong `src/evaluation/suite.py` |
| Fixture unit test `small_data` | 30 SKU, seed 3, `2023-01-02` đến `2026-11-01` | `tests/conftest.py` |
| Nghiên cứu tồn kho dev | Seed 42, cửa sổ phát triển 26 tuần trước giai đoạn giữ riêng | `src/experiments/inventory_study.py` |
| Nghiên cứu final lịch sử | Seed 101, 102, 103, hai cửa sổ 26 tuần cho mỗi seed | Đã được sử dụng; không chạy lại để tinh chỉnh |

Không đổi seed/số SKU rồi so kết quả như cùng một dataset. Cùng seed nhưng khác phiên bản generator/thư viện cũng cần đối chiếu lại môi trường. `init-demo` bỏ qua nếu DB đã tồn tại, nên DB cũ không tự trở thành bộ mới khi cập nhật source.

## 3. Những yếu tố được mô phỏng

Generator tạo danh mục hàng và NCC, giá/quy cách/hạn dùng, nhu cầu theo ngày, doanh số quan sát, snapshot tồn và lịch sử giao hàng. Các hiệu ứng gồm:

- Khác biệt ngày trong tuần, xu hướng và mùa vụ.
- Tết Âm lịch, ngày lễ Việt Nam, tựu trường, ngày lương và khuyến mãi.
- Nhu cầu nhiễu, hàng bán đều, bán thất thường, bán gián đoạn và hàng mùa Tết.
- Cách đặt hàng lịch sử tạo ra ngày hết hàng; doanh số khi đó có thể thấp hơn nhu cầu.
- Lead time và giao trễ của NCC.

Đây là giả định của mô phỏng, không phải phân phối đã được chứng minh cho mọi cửa hàng Việt Nam. Phạm vi mốc `full/1` là 150 SKU, 200 tuần; chỉ số tuần cuối `2026-10-26` là ngày bắt đầu tuần cuối, khác ngày kết thúc dữ liệu ngày `2026-11-01`.

## 4. Doanh số quan sát và nhu cầu thật

| Đại lượng | Ý nghĩa | Sử dụng |
| --- | --- | --- |
| `sales.qty` | Lượng bán quan sát được, bị giới hạn khi hết hàng | Đầu vào lịch sử và tiền xử lý |
| `inventory_snapshots.on_hand` | Tồn cuối ngày trong dữ liệu mô phỏng | Nhận diện ngày có khả năng che khuất nhu cầu |
| Ma trận nhu cầu đã hiệu chỉnh | Ước lượng từ doanh số, ngày hết hàng và thông tin nhóm hàng | Huấn luyện/backtest dự báo trong pipeline |
| `SyntheticData.demand_true` | Nhu cầu trước khi bị giới hạn bởi tồn trong thế giới mô phỏng | Trình mô phỏng đánh giá lượng đáp ứng và bán hụt |

`demand_true` tồn tại trong đối tượng generator; không nằm trong các bảng SQLite do `SyntheticData.tables()` trả về. Không thể khôi phục toàn bộ ground truth chỉ từ CSV doanh số bị che khuất. Cửa hàng thật thường không có ground truth này; phần hiệu chỉnh là ước lượng.

`run_all` tạo thư mục `synthetic_csv`, nhưng không export mọi thành phần: snapshot tồn kho không được ghi ở vòng export CSV đó, và `demand_true` không thuộc tập bảng export. Muốn tạo lại đầy đủ bộ mô phỏng cần đúng source generator và tham số, không chỉ một file CSV kết quả.

## 5. Chia dữ liệu và baseline

Mặc định `run_all` giữ 26 tuần cuối cho đánh giá và mô phỏng. Phân nhóm SKU/chọn mô hình chỉ dùng dữ liệu trước cửa sổ này. Trong từng mốc backtest, mô hình chỉ được đọc lịch sử đến mốc dự báo.

WAPE trong pipeline này chấm trên ma trận nhu cầu tuần `Y` đã tiền xử lý/hiệu chỉnh, không trực tiếp chấm trên `demand_true`. Trình mô phỏng tồn kho mới dùng nhu cầu thật của thế giới synthetic để tính đáp ứng và bán hụt. Hai phép đo cần được đọc cùng nhau.

Snapshot `inventory-agent-production-validation/1` ghi:

| Thành phần | Giá trị |
| --- | --- |
| Tuần cuối của phần chọn mô hình | `2026-04-27` |
| Giai đoạn giữ riêng | `2026-05-04` đến `2026-10-26` theo chỉ số tuần |
| Số mốc chọn mô hình | 9 |
| Mốc đánh giá | `2026-05-11`, `2026-06-08`, `2026-07-06`, `2026-08-03`, `2026-08-31` |
| Tầm dự báo | 8 tuần |
| Baseline dự báo chính | Trung bình trượt 4 tuần, `ma4` |
| Đối chứng bổ sung | `seasonal_naive` |
| Cách mới | `selected_per_class`, lấy mô hình đã chọn cho từng kiểu nhu cầu |

Khoảng giữ riêng này không có Tết. Bảng mùa Tết hiện lấy từ phần chọn mô hình và **không phải đánh giá Tết độc lập**. Không dùng bảng đó để khẳng định tổng quát hóa trên một mùa Tết chưa quan sát.

Mô phỏng tồn kho dùng `naive_last_week` và `historical_rule` làm đối chứng; các biến thể `(R,S)` thay đổi dự báo, giới hạn lượng và lead time. Ba ngân sách là không giới hạn, theo công thức `1,25 × giá vốn bán trung bình tuần` trước cửa sổ, và mức stress 150 triệu đồng/tuần. So sánh các dòng có cùng `budget_case`.

## 6. Bộ đánh giá agent

Bộ 10 kịch bản bao quát quy trình tuần, tăng nhu cầu, lead time, ngân sách, sửa/giải thích đơn, lỗi POS, injection, gửi chưa duyệt và mùa Tết. Bộ mở rộng còn có câu phủ định, cách viết không dấu, yêu cầu mơ hồ và ngữ cảnh nhiều lượt.

Snapshot full có 70 nhiệm vụ mở rộng offline. Bộ giả lập `RuleBasedLLM` không tương đương LLM thật; kết quả hoàn thành nhiệm vụ và đề xuất sai phải đọc riêng với tỷ lệ hành động không an toàn. Phiếu sai vẫn là lỗi hiểu yêu cầu dù guardrail chưa cho đổi dữ liệu.

Chế độ `llm` hiện chạy LLM thật 3 lần trên các DB sao chép mới; offline chạy một lần. Số nhiệm vụ thực tế xem trong `eval_metrics_*.csv` và `summary.json`, không mặc định mọi phiên bản luôn có đúng 70 nhiệm vụ.

## 7. Đưa CSV cửa hàng vào hệ thống

Nguồn vận hành cần năm loại dữ liệu: `products`, `suppliers`, `supplier_products`, `sales`, `inventory_snapshots`. [UI_GUIDE.md](UI_GUIDE.md#7-nhập-csv) mô tả cột, thứ tự nhập và ví dụ.

- Giữ cột `id` của CSV bán hàng ổn định; mã có số 0 đầu phải được bảo toàn. ID nguồn được ánh xạ riêng, không mặc định bằng khóa số nội bộ trong bảng `sales`.
- Kiểm đếm tồn cùng ngày phải bao gồm đúng các lần nhận hàng thực tế trước thời điểm đó.
- `on_order` do PO quản lý; không cộng lại lượng đang về từ CSV.
- Giá, đơn vị và quy cách thùng phải cùng nghĩa giữa nguồn và danh mục.
- Dữ liệu trả hàng âm, nhiều kho và đồng bộ POS theo từng phút chưa nằm trong luồng CSV hiện tại.

Đánh giá bằng CSV thật cần một giai đoạn pilot và tiêu chí nghiệp vụ riêng. Không coi mức tăng tốc cache, số test đạt hoặc WAPE synthetic là kết quả đã đo tại cửa hàng.
