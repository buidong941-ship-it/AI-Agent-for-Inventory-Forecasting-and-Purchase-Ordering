# AI Agent dự báo tồn kho và đặt hàng tự động

Dự báo nhu cầu từ lịch sử bán, cảnh báo sắp hết, tạo đơn mua gửi nhà cung cấp

Triển khai theo [plan.md](plan.md): agent chạy định kỳ, tự dự báo nhu cầu từng SKU, tính tồn kho an toàn / điểm đặt hàng / số lượng đặt, soạn đơn theo nhà cung cấp (MOQ, quy cách thùng, hạn dùng, ngân sách), xin duyệt qua Telegram/web, gửi NCC sau khi duyệt và trả lời câu hỏi tiếng Việt.

**Nguyên tắc:** con số do code tính (thống kê/ML + công thức tồn kho), LLM chỉ điều phối – giải thích – giao tiếp; con người duyệt trước khi chi tiền; mọi hành động có audit log.

## Cấu trúc

```
src/
  config.py              cấu hình (.env)
  db/schema.py           lược đồ CSDL (SQLite; cấu trúc tương thích PostgreSQL)
  etl/                   lịch Việt Nam (Tết Âm lịch…), dữ liệu mô phỏng, connector POS/CSV
  forecasting/           tiền xử lý (censored demand, ngoại lai), ABC + ADI/CV², mô hình, backtest, engine
  inventory/policy.py    SS, ROP, order-up-to (R,S), EOQ
  po_builder/builder.py  thùng, MOQ, hạn dùng, hạn mức, ngân sách, gộp theo NCC
  simulation/            trình mô phỏng tồn kho + 3 chính sách
  service.py             lớp nghiệp vụ dùng chung (tool, API, dashboard, scheduler)
  agent/                 tools, prompts, runner (Claude API tool use), guardrails, LLM offline, 10 kịch bản
  notify/                Console / Telegram (nút Duyệt – Từ chối)
  api/main.py            FastAPI
  workflows.py           quy trình tuần + cảnh báo hằng ngày
  scheduler.py           APScheduler (Thứ Hai 6:00, hằng ngày 7:00)
  experiments/run_all.py toàn bộ thực nghiệm → docs/report/results/REPORT.md
dashboard/app.py         Streamlit
tests/                   unit test + tests/agent_scenarios (10 kịch bản mục 13)
kaggle/                  đóng gói & chạy test/thực nghiệm trên Kaggle
```

## Mô hình dự báo
| Nhóm | Mô hình |
|---|---|
| Baseline | Naive theo mùa (52 tuần), trung bình trượt 4 tuần |
| Thống kê | SES, Croston-SBA, TSB (tự cài), AutoETS, AutoARIMA (statsforecast) |
| ML | LightGBM toàn cục (lag, rolling, tuần trong năm, số tuần tới Tết, doanh số tuần "cùng vị trí so với Tết" năm trước, lễ, tựu trường, nhóm hàng), dự báo trực tiếp nhiều bước |
| Ensemble | TB(AutoETS, LightGBM) |

Mô hình được chọn **theo kiểu nhu cầu** (smooth / erratic / intermittent / lumpy / seasonal-Tết / new) dựa trên WAPE backtest rolling-origin; nhóm hàng Tết chọn theo các mốc 6 và 3 tuần trước Tết.

## Chạy

> Theo yêu cầu, máy cá nhân chỉ dùng để lưu mã nguồn; kiểm thử và thực nghiệm chạy trên **Kaggle** (tài khoản `elylish11`).

```powershell
# đóng gói & đẩy lên Kaggle (mode: tests | quick | full)
$c = Get-Content D:\User\Documents\kaggle_api_key\elylish11.json | ConvertFrom-Json
$env:KAGGLE_USERNAME=$c.username; $env:KAGGLE_KEY=$c.key
python kaggle/build_kernel.py --mode full
python -m kaggle kernels push -p kaggle/kernel
python -m kaggle kernels output elylish11/inventory-agent-forecasting -p kaggle/output
```

Muốn agent dùng Claude thay vì chế độ offline: thêm Kaggle Secret `ANTHROPIC_API_KEY` cho notebook (hoặc biến môi trường khi chạy nơi khác). Model mặc định `claude-opus-5-5`, effort `medium`, có `fallbacks: "default"`.

Triển khai thật (máy chủ):
```bash
cp .env.example .env      # điền ANTHROPIC_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
docker compose up         # init CSDL demo + API :8000 + dashboard :8501 + scheduler
python -m src.cli import-csv data/raw   # nạp dữ liệu thật (CSV export từ POS)
```

## Guardrails
- Agent **không có tool duyệt đơn**; `send_po_to_supplier` chỉ chạy khi PO ở trạng thái `approved` và có `approved_by` là người (không phải "agent").
- Hạn mức số lượng / SKU, chặn số âm / SKU không tồn tại, ngân sách tuần ưu tiên nhóm A & hàng sắp hết.
- Văn bản trong dữ liệu (tên hàng, ghi chú NCC) giống câu lệnh → đánh dấu "DỮ LIỆU KHẢ NGHI" và báo người quản lý.
- Đối chiếu mọi con số trong tin nhắn của LLM với kết quả tool; số không khớp bị gắn cảnh báo, tin nhắn xin duyệt kèm bảng đối chiếu.
- LLM lỗi → vẫn gửi bảng đề xuất dạng thô; API POS lỗi → dùng dữ liệu gần nhất và báo rõ.
- Bảng `agent_logs` ghi mọi lần gọi tool và hành động người dùng.

## Kết quả
Xem [docs/report/results/REPORT.md](docs/report/results/REPORT.md) (sinh tự động bởi Kaggle run).
