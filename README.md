# AI Agent dự báo tồn kho và đặt hàng tự động

Trợ lý quản lý tồn kho cho cửa hàng bán lẻ: dự báo nhu cầu, cảnh báo hàng sắp hết, đề xuất đơn mua theo nhà cung cấp và hỗ trợ hỏi đáp tiếng Việt. Dashboard dùng **Streamlit**; nghiệp vụ dùng **Python, SQLite, FastAPI, LightGBM** và các mô hình thống kê; agent hỗ trợ DeepSeek/Claude hoặc chế độ offline theo luật.

**Luồng demo:** xem tồn kho → xem dự báo → sửa đề xuất → người quản lý duyệt → mô phỏng gửi đơn → xem lịch sử thao tác. Số lượng và ngân sách được tính/kiểm tra bằng code; agent không có công cụ tự duyệt đơn.

## Bắt đầu từ đâu?

| Bạn muốn làm gì? | Đi đến |
| --- | --- |
| HR/người chấm đã được cung cấp link dashboard | [Mở UI](#mo-ui) rồi [kiểm thử bằng tay](#kiem-thu-tay) |
| Tự khởi động demo từ repository | [Khởi động trên Kaggle](#khoi-dong-kaggle) |
| Xem bằng chứng kiểm thử và giới hạn kết quả | [Kết quả và phạm vi minh chứng](#ket-qua) |
| Chạy bộ test hoặc đọc thiết kế | [Kiểm thử tự động](#kiem-thu-tu-dong) và [cấu trúc mã nguồn](#cau-truc) |

<a id="mo-ui"></a>
## 1. Mở UI để xem demo

Nếu người trình bày đã khởi động notebook, mở link `https://….trycloudflare.com` họ cung cấp. Chờ trang tải và kiểm tra thanh bên có tên cửa hàng, dòng **Dữ liệu đến…**, danh sách **Màn hình** và ô **Người thao tác**. Để tên `quan_ly` khi thử demo.

Link được tạo theo từng phiên, chưa có URL demo thường trực trong repository. Nếu chưa được cung cấp link hoặc link hết hạn, người trình bày cần thực hiện mục 2. Người chỉ xem UI không cần cài Python hoặc cung cấp API key.

**Phạm vi demo:** dữ liệu mô phỏng, không phải tồn kho cửa hàng thật. Dashboard hiện chưa có đăng nhập; ô **Người thao tác** là tên ghi lịch sử, không phải tài khoản đã xác thực. Chỉ chia sẻ tunnel trong buổi đánh giá. Nút **Gửi NCC** trên dashboard ghi file đơn và cập nhật trạng thái mô phỏng, không chứng minh nhà cung cấp thật đã nhận đơn.

<a id="khoi-dong-kaggle"></a>
## 2. Tự khởi động UI trên Kaggle

Cần tài khoản Kaggle có thể bật Internet cho notebook, mã nguồn repository và trình duyệt. Không cần API key để thử luồng cơ bản: khi không có key, agent dùng chế độ offline theo luật. Máy cá nhân dùng để lưu/đóng gói source; chạy ứng dụng, tests và experiments trên Kaggle.

### Bước A — Đưa source lên Dataset riêng tư

1. Nén các thư mục `src/`, `dashboard/`, `tests/`, `docs/` và hai file `requirements.txt`, `pytest.ini` thành `inventory-agent-src.zip`. Giữ nguyên cấu trúc thư mục; không kèm `.env`, API key hoặc dữ liệu cửa hàng thật. Nếu đóng gói từ bản làm việc local, trong `docs/` chỉ lấy các CSV, `backtest_long.csv.gz` và PNG phục vụ dashboard tại `docs/report/results/`; bỏ qua log, database và tài liệu nội bộ đã được `.gitignore` loại khỏi Git.
2. Trên Kaggle, tạo **New Dataset**, tải zip lên, để **Private** và tạo Dataset. `docs/report/results/` cung cấp số liệu có sẵn cho màn hình đánh giá và so sánh backtest.
3. Tải file [`kaggle/ui_notebook.ipynb`](kaggle/ui_notebook.ipynb) từ repository về máy để import ở bước tiếp theo.

### Bước B — Chuẩn bị notebook

1. Tạo **New Notebook**, chọn **File → Import Notebook** và import `ui_notebook.ipynb`.
2. Trong **Add Input**, gắn Dataset vừa tạo. Bật **Internet** trong Settings; hoàn tất xác minh tài khoản nếu Kaggle yêu cầu.
3. Lần demo đầu không cần cấu hình Secrets. Nếu muốn dùng LLM thật, thêm và cấp quyền truy cập `DEEPSEEK_API_KEY` hoặc `ANTHROPIC_API_KEY` qua **Secrets**. Telegram là phần mở rộng tùy chọn, không cần cho checklist dashboard.

### Bước C — Chạy đúng các cell

Các số dưới đây là **thứ tự 9 cell code của notebook gốc**, không tính cell Markdown. **Chạy lần lượt cell 1–6; không bấm Run All vì cell 9 sẽ dừng UI.**

| Cell | Thao tác | Dấu hiệu thành công |
| --- | --- | --- |
| 1 | Chép source từ Dataset vào thư mục làm việc | In đường dẫn `/kaggle/working/inventory-agent` và danh sách file |
| 2 | Cài thư viện | Cell kết thúc, không có lỗi cài đặt |
| 3 | Nạp cấu hình và Secrets tùy chọn | In `RESULTS_DIR`; thông báo key **chưa có** vẫn hợp lệ cho demo offline |
| 4 | Tạo dữ liệu demo và chạy quy trình tuần | Có thông báo tạo CSDL và tóm tắt đề xuất đơn hàng |
| 5 | Khởi động dashboard | Hiện **Streamlit đã chạy ✔**; Telegram tắt nếu không có token |
| 6 | Mở tunnel | Hiện link **Dashboard: https://….trycloudflare.com** |

Bấm link ở cell 6. Nếu trang chưa lên ngay, đợi khoảng 10–20 giây rồi tải lại. Lần khởi động đầu có thể lâu hơn do cài thư viện và tính dự báo; đợi từng cell kết thúc trước khi chạy cell tiếp theo.

- **Cell 7:** tùy chọn gửi link qua Telegram; bỏ qua khi chỉ xem dashboard.
- **Cell 8:** xem tiến trình và cuối log Streamlit, có thể chạy để kiểm tra lỗi.
- **Cell 9:** chỉ chạy khi kết thúc buổi demo; cell này tắt Streamlit, scheduler và tunnel.

Giữ phiên notebook hoạt động trong lúc thử. Khi phiên kết thúc hoặc dịch vụ dừng, link mất hiệu lực. Link hiện tại cũng nằm ở `/kaggle/working/UI_URL.txt`.

<a id="kiem-thu-tay"></a>
## 3. Kiểm thử bằng tay trên dashboard

Thực hiện sau cell 6, với dữ liệu demo mới. Ghi lại mã đơn **PO** và mã hàng **SKU** để đối chiếu giữa các màn hình; không cần khớp một con số cố định trong README.

Sau thao tác **Lưu/Duyệt/Gửi/Từ chối**, chuyển sang màn hình khác rồi quay lại để lấy trạng thái mới. Đơn **Đã gửi NCC/Đã hủy** bị ẩn bởi bộ lọc mặc định; chọn thêm trạng thái tương ứng để xem lại.

| # | Màn hình và thao tác | Kết quả mong đợi |
| --- | --- | --- |
| 1 | **Tổng quan tồn kho**: xem bảng, chọn một **Nhóm hàng** và một **Trạng thái** đang có | Bảng lọc đúng nhóm/trạng thái; thấy tồn, đang về, số ngày đủ bán và lead time. Xóa bộ lọc để xem lại toàn bộ. |
| 2 | **Dự báo**: chọn một **Mặt hàng** | Có lịch sử thực tế, dự báo, khoảng dự báo và tên mô hình. Nếu có file backtest, có thêm lựa chọn so sánh dự báo quá khứ. |
| 3 | **Đơn đặt hàng**: chọn một đơn **Chờ duyệt**, ghi mã PO và một SKU trong đơn | Thấy nhà cung cấp, tổng tiền và lý do đề xuất từng dòng. Nút **📤 Gửi NCC** chưa bấm được khi đơn chưa duyệt. |
| 4 | Trên đơn đó, mở **✏️ Sửa số lượng**, chọn **Dòng**, nhập số thùng nhỏ hơn số hiện tại rồi **Lưu** (ví dụ 3 → 2) | Có thông báo số lượng cũ → mới; tải lại màn hình thấy số lượng chốt và tổng tiền cập nhật. **Lịch sử duyệt** có `line_updated`. Nếu chỉ có 1 thùng, có thể thử 0 trên một dòng. |
| 5 | Nhập số âm vào **Số thùng** | Trường nhập có giới hạn tối thiểu 0, không cho lưu số âm. Đây là kiểm tra UI; kiểm tra guardrail ở service nằm trong bộ test tự động. |
| 6 | Bấm **✅ Duyệt** đơn đã sửa, rồi mở lại đơn | Trạng thái **Đã duyệt**, có `approved_by = quan_ly`; không còn phần sửa số lượng; nút **📤 Gửi NCC** được bật. |
| 7 | Bấm **📤 Gửi NCC** một lần; chọn thêm trạng thái **Đã gửi NCC** trong bộ lọc | Đơn chuyển sang **Đã gửi NCC**, lịch sử có `sent`; màn hình tồn kho cập nhật lượng đang về cho SKU liên quan. Đây là mô phỏng gửi bằng file. |
| 8 | Chọn **một đơn Chờ duyệt khác**, bấm **❌ Từ chối**; thêm **Đã hủy** vào bộ lọc | Đơn thành **Đã hủy**, có sự kiện `rejected`; không thể gửi đơn đó. |
| 9 | **Chat thử**: nhập `Mặt hàng nào sắp hết?` | Có câu trả lời tiếng Việt và dòng **Tool:**. Đối chiếu SKU được nêu với tồn kho/lead time; không yêu cầu câu trả lời giống từng chữ. |
| 10 | **Nhật ký agent**: xem lần chạy và **Hành động người dùng & sự kiện đơn hàng** | Tìm được mã PO, người thao tác và các sự kiện vừa thực hiện. |
| 11 | **Đánh giá hệ thống**: mở các tab **Dự báo**, **Mô phỏng tồn kho**, **Metric agent**, **Kịch bản agent** | Hiện bảng/biểu đồ từ các file kết quả đã đóng gói. Đây là kết quả lưu sẵn, không phải một thí nghiệm vừa được chạy khi mở tab. |

Nếu không có đơn chờ duyệt, tại **Đơn đặt hàng** bấm **▶ Chạy quy trình đặt hàng tuần ngay** một lần và chờ hoàn tất. Không bấm liên tục vì mỗi lần có thể tạo thêm đơn demo.

**Ghi nhận kết quả:** lưu ảnh màn hình tổng quan, chi tiết PO sau sửa, lịch sử duyệt/gửi và một câu chat. Với lỗi, ghi bước thực hiện, mã PO/SKU, thông báo thực tế và cuối log ở cell 8. Checklist này là hướng dẫn manual test; chưa có xác nhận toàn bộ checklist đã được chạy trực tiếp qua trình duyệt.

### Thử lại từ dữ liệu ban đầu

Chạy cell **9** để dừng các dịch vụ, sau đó chạy lại lần lượt **1–6**. Cell 1 xóa bản làm việc và chép source mới; cell 4 tạo lại CSDL demo. Các thao tác sửa/duyệt/gửi trước đó trong phiên demo sẽ mất.

Khi sửa source: tải zip mới lên Dataset bằng **New Version**, cập nhật Input của notebook rồi thực hiện lại luồng trên.

## 4. Xử lý lỗi khởi động thường gặp

| Hiện tượng | Cách kiểm tra/xử lý |
| --- | --- |
| `Chưa thấy mã nguồn` ở cell 1 | Gắn đúng Dataset qua Add Input; Dataset phải chứa đường dẫn `src/cli.py`. |
| Cell 2 tải thư viện lỗi | Kiểm tra Internet của notebook; xử lý lỗi cài đặt trước khi chạy tiếp. |
| Cell 4 không tạo đơn hoặc có traceback | Xem output của cả hai lệnh `init-demo` và `weekly`; không chỉ dựa vào trạng thái cell đã kết thúc. |
| Link vừa tạo đã không mở được | Kiểm tra đã chạy nhầm cell 9 chưa. Nếu đã dừng dịch vụ, chạy lại cell 5–6 để mở UI. |
| Trang báo lỗi tunnel hoặc mất kết nối | Chạy cell 8; nếu Streamlit còn chạy, chạy lại cell 6 và dùng link mới. Nếu Streamlit đã dừng, xem `streamlit.log`, xử lý lỗi rồi chạy lại cell 5–6. |
| Không có bảng đánh giá/so sánh backtest | Kiểm tra Dataset có `docs/report/results/` và `RESULTS_DIR` ở cell 3 trỏ đúng thư mục. Không cần chạy lại toàn bộ experiments chỉ để mở demo. |

Log notebook nằm tại `/kaggle/working/logs/`: `streamlit.log`, `scheduler.log`, `cloudflared.log`.

<a id="kiem-thu-tu-dong"></a>
## 5. Kiểm thử tự động trên Kaggle

Dành cho người phát triển/người chấm kỹ thuật. Từ thư mục repository trên máy đóng gói, cấu hình Kaggle CLI bằng thông tin đăng nhập của **chính bạn**, rồi chạy (thay `YOUR_KAGGLE_USERNAME`):

```powershell
python kaggle/build_kernel.py --mode tests --user YOUR_KAGGLE_USERNAME
python -m kaggle kernels push -p kaggle/kernel
python -m kaggle kernels status YOUR_KAGGLE_USERNAME/inventory-agent-forecasting
# Chỉ tải kết quả khi kernel đã chạy xong:
python -m kaggle kernels output YOUR_KAGGLE_USERNAME/inventory-agent-forecasting -p kaggle/output
```

- `tests`: chạy pytest; `quick`: tests + thực nghiệm rút gọn; `full`: tests + toàn bộ thực nghiệm.
- Trong môi trường Kaggle, `python -m pytest -q` chạy bộ test; `python -m pytest tests/test_forecasting.py -q` chạy riêng phần dự báo.
- Đối chiếu **cùng một lần chạy**: `STATUS.txt` phải ghi `pytest_exit_code=0`, log `pytest_output.txt` và JUnit `pytest.xml` phải không có failures/errors.
- Unit tests cố định `LLM_PROVIDER=offline`. Kịch bản LLM thật cần cấu hình riêng, không được suy ra từ test offline.

<a id="ket-qua"></a>
## 6. Kết quả và phạm vi minh chứng

Lần kiểm thử bản sửa ngày 11/11/2026 trên Kaggle: **79 passed, 1 skipped**, mã thoát pytest `0`. Log/JUnit là output sinh khi chạy test, không đưa vào repository; xem mục 5 để tự chạy lại và lấy bằng chứng kiểm thử.

Các bảng/biểu đồ mẫu trong `docs/report/results/` phục vụ màn hình đánh giá, được tạo từ dữ liệu synthetic. Mức cải thiện WAPE 18,5% trong thực nghiệm cũ chưa phải kết quả đánh giá độc lập ngoài mẫu: cần hoàn thiện cách tách tập chọn mô hình/đánh giá và chạy lại. Kết quả agent offline không chứng minh chất lượng LLM thật. Báo cáo đầy đủ được sinh lại bằng chế độ `full`, không lưu trong Git.

Các việc còn mở: tách validation/test theo thời gian, xác thực API/dashboard, xử lý gửi đơn đồng thời và đối soát khi gửi lỗi.

<a id="cau-truc"></a>
## 7. Cấu trúc mã nguồn và thiết kế

```text
src/
  etl/              Dữ liệu mô phỏng, lịch Việt Nam, connector POS/CSV
  forecasting/      Tiền xử lý, phân nhóm SKU, mô hình, backtest
  inventory/        Tồn kho an toàn, điểm đặt hàng, chính sách (R,S)
  po_builder/       MOQ, quy cách thùng, hạn dùng, ngân sách
  service.py        Nghiệp vụ dùng chung cho UI, API, agent
  agent/            Tool, điều phối LLM, offline, guardrail
  db/               Schema SQLite và truy cập dữ liệu
  notify/           Console và Telegram
  api/              FastAPI
  workflows.py      Quy trình tuần và cảnh báo ngày
  scheduler.py      Lịch chạy và Telegram bot
  experiments/      Sinh báo cáo thực nghiệm
dashboard/app.py    UI Streamlit
tests/              Unit/integration tests và kịch bản agent
kaggle/             Notebook UI và bộ đóng gói kernel
docs/report/results/  CSV và biểu đồ mẫu cho dashboard
```

Mô hình gồm seasonal naive, trung bình trượt, SES, Croston-SBA, TSB, AutoETS/AutoARIMA, LightGBM và ensemble. Phân nhóm SKU dùng ABC và kiểu nhu cầu; đặc trưng dự báo có mùa Tết/lễ. Xem [thiết kế chi tiết](plan.md).

## 8. Tùy chọn: LLM thật, Telegram và Docker

**LLM:** `LLM_PROVIDER=auto` ưu tiên DeepSeek nếu có `DEEPSEEK_API_KEY`, tiếp đến Claude nếu có `ANTHROPIC_API_KEY`, còn lại dùng offline theo luật. Cấu hình tham khảo trong [.env.example](.env.example). Không đưa key vào mã nguồn, zip hoặc ảnh chụp.

**Telegram:** thêm Secrets `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_ALLOWED_USERS` rồi chạy lại notebook từ bước cấu hình. Cell 5 bật scheduler/bot; cell 7 gửi link dashboard. Có lệnh `/donhang`, `/tonkho`, `/chay`, `/help` và nút xem/sửa/duyệt/từ chối. Khác dashboard, luồng Telegram có thể gửi thông báo thực qua token đã cấu hình; dùng bot/chat thử nghiệm.

**Docker trên máy chủ thử nghiệm** (cần Docker Compose, chỉ dùng dữ liệu demo và mạng được kiểm soát):

```bash
cp .env.example .env
# Điền cấu hình cần dùng trong .env.
docker compose up --build
```

Dashboard: `http://localhost:8501`; API docs: `http://localhost:8000/docs`. Dữ liệu lưu trong `data/`. Đây là phương án triển khai thử; luồng đánh giá chính của repository vẫn là Kaggle.
