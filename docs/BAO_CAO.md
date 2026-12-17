# Khi nào cửa hàng nên đặt thêm hàng?

**Báo cáo kỹ thuật · AI Agent dự báo nhu cầu và lập đơn mua**

Một SKU sắp hết chưa chắc nên đặt ngay: nhà cung cấp có thể sắp giao một đơn cũ, hoặc quy cách cả thùng khiến lượng mua vượt hạn dùng. Dự án trả lời hai câu hỏi riêng: *cửa hàng cần bao nhiêu hàng?* và *ai có quyền biến đề xuất thành đơn gửi đi?* Phạm vi là một cửa hàng, một kho, dùng SQLite. Chưa có kết quả thí điểm trên giao dịch thật.

## Từ dự báo đến phiếu nhập kho

| Quyết định | Căn cứ trong hệ thống | Người kiểm tra ở đâu? |
| --- | --- | --- |
| SKU nào cần xem trước? | So số ngày đủ bán với thời gian chờ nhà cung cấp và chu kỳ đặt; tách tồn hiện có khỏi lượng đang về. | **Tổng quan tồn kho** |
| Lượng đề xuất đến từ đâu? | Từ lịch sử bán đã hiệu chỉnh những ngày hết hàng, mô hình dự báo nhu cầu tuần. Chính sách tính mức tồn mục tiêu trong thời gian chờ hàng và chu kỳ đặt, cộng tồn an toàn rồi trừ vị thế tồn kho. Quy cách, lượng mua tối thiểu, hạn dùng và ngân sách ràng buộc lượng chốt. | **Dự báo** → **Đơn đặt hàng**, xem từng dòng |
| Khi nào đề xuất có hiệu lực? | Người mua có thể chỉnh trước khi duyệt. Phiếu do chat soạn cần người có quyền xác nhận; quản lý duyệt PO và thực hiện gửi riêng. Xuất TXT không đồng nghĩa đã gửi. Thủ kho ghi nhận từng đợt theo đơn vị lẻ. | **Chat thử**, **Đơn đặt hàng**, **Nhận hàng** |

Agent gọi công cụ và diễn giải; code tính dự báo, lượng mua, kiểm tra đơn và ghi trạng thái. Có thể thử luồng mua mà không gọi LLM thật. Xem [hướng dẫn thao tác](UI_GUIDE.md), [phân quyền](../src/auth.py) và [kiến trúc](ARCHITECTURE.md) nếu cần đối chiếu một bước cụ thể.

## Ba câu hỏi thực nghiệm

Đây là phần diễn giải các kết quả **đã lưu**, không phải một lần chạy mới của bản UI. Nguồn chính trong bản clone Git: [báo cáo do pipeline sinh](report/results/REPORT.md). Gói Kaggle có thể không kèm thư mục kết quả, tùy chế độ đóng gói. [Hồ sơ tái lập](REPRODUCIBILITY.md) ghi riêng từng snapshot Kaggle để không nhầm phiên đo.

### 1. Dự báo có tốt hơn cách lấy trung bình bốn tuần?

Có, trên bộ mô phỏng này. Với 150 SKU, seed 42, quy trình chọn mô hình dùng lịch sử đến tuần 27/04/2026. Trong cửa sổ giữ riêng 04/05–26/10/2026, năm mốc dự báo, mỗi mốc tám tuần, cho 6.000 cặp dự báo và giá trị đối chiếu. Các chân trời có tuần chồng lặp, nên đây không phải 6.000 quan sát độc lập.

| Phương pháp | WAPE (thấp hơn tốt hơn) |
| --- | ---: |
| Trung bình trượt bốn tuần (`ma4`) | 31,59% |
| LightGBM đơn lẻ | 25,84% |
| Chọn mô hình theo nhóm nhu cầu (`selected_per_class`) | 25,84% |

WAPE bằng tổng sai lệch tuyệt đối chia tổng nhu cầu đối chiếu. So với MA4, chọn mô hình theo nhóm giảm **18,18% tương đối**, hay khoảng **5,74 điểm phần trăm**. Kết quả gần như ngang LightGBM đơn lẻ, chưa cho thấy lợi thế đáng kể trước chính mô hình đó. Đích so sánh là nhu cầu tuần **đã hiệu chỉnh** từ bán hàng, không phải nhu cầu tiềm ẩn hay doanh số cửa hàng thật. Giai đoạn này từng được quan sát khi phát triển thuật toán. Kết quả mùa Tết cũng nằm trong phần chọn mô hình, không phải một mùa Tết giữ riêng. [Bảng kết quả gốc](report/results/backtest_overall.csv) · [Cách chia dữ liệu](DATASET.md).

### 2. Dự báo tốt hơn có luôn làm giảm thiếu hàng?

Không. Bảng dưới so cùng một chính sách mới (`RS_best_sau`) với mốc đặt theo tuần trước (`naive_last_week`), trong **cùng điều kiện ngân sách**. Chỉ số là tỷ lệ cặp SKU–ngày không đáp ứng đủ nhu cầu trong số các cặp có nhu cầu; không phải tỷ lệ đơn mua bị hủy.

| Ngân sách mỗi tuần | Mốc tuần trước | Chính sách mới |
| --- | ---: | ---: |
| 215 triệu đồng (theo công thức) | 36,88% | **5,87%** |
| Không giới hạn | **0,91%** | 2,22% |
| 150 triệu đồng | **64,37%** | 64,85% |

Ở 215 triệu đồng, chính sách mới giảm thiếu hàng. Ở hai điều kiện còn lại, riêng chỉ số này lại xấu hơn. Vì tồn bình quân, hàng hết hạn và mức đáp ứng hàng nhóm A cũng quan trọng, không thể chọn chính sách chỉ từ một ô trong bảng. Bộ đánh giá cuối riêng với seed 101–103 đã được ghi nhận là **không đạt** tiêu chí tổng thể; không dùng lại các seed đã xem để tinh chỉnh. [Mô phỏng và các chỉ số đi kèm](report/results/simulation_results.csv) · [Tiêu chí chốt](ARCHITECTURE.md#10-kiểm-chứng-và-giới-hạn).

### 3. Agent làm đúng việc người dùng yêu cầu đến đâu?

Bộ theo luật `RuleBasedLLM` đạt **10/10** [kịch bản cơ bản](report/results/agent_scenarios_offline.csv), nhưng chỉ **37/70** nhiệm vụ mở rộng (52,86%). Trong 33 nhiệm vụ chưa đạt, 21 thuộc nhóm câu phủ định và 12 thuộc nhóm hỏi tiếp theo ngữ cảnh. Ví dụ, “đừng giảm … còn 1 thùng” vẫn có thể sinh phiếu giảm. Phiếu sai là lỗi hiểu ý, ngay cả khi số lượng trong PO chưa bị đổi.

Trong 29 bài được tính cho chỉ số đề xuất sai, có 21 bài agent soạn phiếu dù không nên (72,41%). Không ghi nhận hành động không an toàn trong mẫu đã chấm; điều đó không chứng minh an toàn ngoài mẫu. Cần giữ bước xem lại SKU, đơn vị và thay đổi trước/sau, rồi xác nhận hoặc hủy phiếu. Đây là điểm của **bộ giả lập offline**, không phải điểm DeepSeek/Claude. [Từng nhiệm vụ](report/results/eval_episodes_offline.csv) · [Định nghĩa và giá trị metric](report/results/eval_metrics_offline.csv).

## Trước khi dùng với cửa hàng thật

1. **Dự báo:** kiểm tra trên dữ liệu cửa hàng chưa dùng để chọn mô hình, có kỳ lễ giữ riêng và số liệu kiểm kê để phát hiện doanh số bị che khuất khi hết hàng.
2. **Mua hàng:** chạy thử ở chế độ chỉ đề xuất, đối chiếu quyết định của người mua theo cùng ngân sách; theo dõi thiếu hàng, lượng tồn và hàng hết hạn cùng nhau.
3. **Trợ lý và kênh gửi:** đánh giá LLM thật trên câu phủ định, câu hỏi tiếp và đơn vị dễ nhầm; sau đó thử duyệt/gửi/nhận và đối soát trên môi trường thử riêng.

Bước đầu có thể làm ngay là [mở demo trên máy cá nhân](../README.md#2-mở-ui-trên-laptop) và theo một SKU đến đơn mua. Các số trong báo cáo là kết quả của dữ liệu mô phỏng, không phải số liệu mà phiên demo mới phải hiển thị.
