# Kế hoạch dự án: AI Agent dự báo tồn kho và đặt hàng tự động

> Phiên bản: 1.0 · Ngày lập: 02/11/2026
> Đối tượng áp dụng: doanh nghiệp bán lẻ / phân phối vừa và nhỏ (mini mart, cửa hàng tạp hóa, nhà phân phối, shop online)

---

## 1. Tổng quan

### 1.1. Bài toán
Doanh nghiệp nhỏ thường đặt hàng theo cảm tính của chủ hoặc thủ kho. Hậu quả:
- **Hết hàng** (stockout): mất doanh thu, khách chuyển sang đối thủ.
- **Tồn kho quá nhiều**: chôn vốn, tốn chỗ, hàng hết hạn / lỗi mốt.
- **Tốn thời gian**: mỗi tuần mất nhiều giờ kiểm kho, tính toán, nhắn tin cho từng nhà cung cấp.
- Không lường trước được mùa cao điểm (Tết, lễ, mùa tựu trường, khuyến mãi).

### 1.2. Giải pháp
Xây dựng một **AI Agent** chạy định kỳ (hằng ngày / hằng tuần), có khả năng:
1. Tự lấy dữ liệu bán hàng và tồn kho.
2. Dự báo nhu cầu từng mặt hàng cho các tuần tới.
3. Tính điểm đặt hàng lại, tồn kho an toàn và số lượng cần đặt.
4. Soạn đơn đặt hàng (PO) theo từng nhà cung cấp, tuân thủ ràng buộc (MOQ, quy cách thùng, ngân sách).
5. Gửi cho người quản lý **duyệt** qua Zalo / Telegram / web.
6. Sau khi duyệt: gửi đơn cho nhà cung cấp, ghi nhận, theo dõi ngày giao.
7. Trả lời câu hỏi bằng tiếng Việt: *"Vì sao tuần này đặt nhiều sữa vậy?"*, *"Mặt hàng nào sắp hết?"*.

### 1.3. Nguyên tắc thiết kế cốt lõi
- **Con số do code tính, không do LLM tính.** Dự báo và công thức tồn kho chạy bằng mô hình thống kê / ML có thể kiểm chứng. LLM chỉ điều phối, giải thích, xử lý ngoại lệ và giao tiếp.
- **Con người duyệt trước khi chi tiền.** Không có đơn nào gửi đi khi chưa được duyệt (ít nhất ở giai đoạn đầu).
- **Mọi hành động đều có log** để truy vết.

---

## 2. Mục tiêu và chỉ số thành công (KPI)

| Nhóm | Chỉ số | Mục tiêu tham khảo |
|---|---|---|
| Dự báo | WAPE (sai số % có trọng số) | Tốt hơn baseline (trung bình trượt) ít nhất 15–20% |
| Dự báo | Bias (thiên lệch) | Trong khoảng ±5% |
| Tồn kho | Tỷ lệ hết hàng (stockout rate) | Giảm so với cách đặt hàng hiện tại |
| Tồn kho | Fill rate (tỷ lệ đáp ứng đơn) | ≥ 95% với nhóm hàng A |
| Tồn kho | Số ngày tồn kho (days of inventory) | Giảm so với hiện tại mà không tăng hết hàng |
| Vận hành | Thời gian lập đơn hàng mỗi tuần | Giảm ≥ 70% |
| Agent | Tỷ lệ đơn đề xuất được duyệt không sửa | ≥ 80% sau 1 tháng chạy |
| Agent | Tỷ lệ gọi tool đúng trong bộ kịch bản test | ≥ 95% |

> Các mục tiêu trên là đề xuất ban đầu; cần chốt lại sau khi đo hiện trạng (baseline) ở Giai đoạn 1.

---

## 3. Phạm vi

### Trong phạm vi
- 1 cửa hàng / 1 kho (có thể mở rộng nhiều chi nhánh sau).
- 100–2.000 mã hàng (SKU).
- Dự báo theo **tuần** (hoặc ngày cho hàng bán nhanh), tầm nhìn 4–8 tuần.
- Đặt hàng với nhiều nhà cung cấp, mỗi nhà có lead time, MOQ, giá riêng.
- Kênh duyệt: Telegram bot (dễ làm demo) và/hoặc Zalo OA; dashboard web.

### Ngoài phạm vi (giai đoạn đầu)
- Điều chuyển hàng giữa nhiều kho.
- Tối ưu giá bán / khuyến mãi.
- Tự động thanh toán cho nhà cung cấp.
- Tích hợp ERP lớn (SAP, Oracle).

---

## 4. Người dùng và tình huống sử dụng

| Vai trò | Nhu cầu |
|---|---|
| Chủ cửa hàng / Quản lý | Nhận đề xuất đơn hàng, duyệt nhanh trên điện thoại, xem báo cáo tồn kho |
| Thủ kho | Cập nhật hàng nhập, kiểm kê, báo hàng hỏng |
| Nhà cung cấp | Nhận đơn hàng rõ ràng (PDF / tin nhắn / email) |

**User stories chính**
1. *Là chủ cửa hàng*, sáng thứ Hai tôi muốn nhận tin nhắn: "Tuần này đề xuất 3 đơn hàng, tổng 18,5 triệu. [Xem] [Duyệt] [Sửa]".
2. *Là chủ cửa hàng*, tôi muốn được cảnh báo ngay khi một mặt hàng bán chạy bất thường và sắp hết trước kỳ đặt hàng.
3. *Là chủ cửa hàng*, tôi muốn hỏi "tại sao đặt 20 thùng nước suối?" và nhận giải thích dễ hiểu (dự báo bao nhiêu, đang tồn bao nhiêu, lead time mấy ngày).
4. *Là thủ kho*, khi nhận hàng tôi muốn xác nhận số lượng thực nhận để hệ thống cập nhật.
5. *Trước Tết*, tôi muốn agent tự tính thêm nhu cầu mùa cao điểm và báo trước nhóm hàng cần đặt sớm.

---

## 5. Kiến trúc hệ thống

```
┌─────────────────────────────────────────────────────────────────┐
│                         NGUỒN DỮ LIỆU                            │
│  POS (KiotViet / Sapo / Haravan API) · File Excel/CSV · Sheets   │
└──────────────────────────────┬──────────────────────────────────┘
                               │ (1) ETL định kỳ
                               ▼
┌─────────────────────────────────────────────────────────────────┐
│                   CƠ SỞ DỮ LIỆU (PostgreSQL)                     │
│  products · sales · inventory · suppliers · purchase_orders ...  │
└───────┬──────────────────────┬──────────────────────┬───────────┘
        │                      │                      │
        ▼ (2)                  ▼ (3)                  ▼
┌───────────────┐    ┌──────────────────┐    ┌──────────────────┐
│ Forecasting   │───▶│ Inventory Policy │───▶│  PO Builder      │
│ Engine        │    │ (SS, ROP, Qty)   │    │ (MOQ, thùng, ngân│
│ (thống kê/ML) │    │                  │    │  sách, gộp NCC)  │
└───────────────┘    └──────────────────┘    └────────┬─────────┘
                                                      │
                               ┌──────────────────────┘
                               ▼ (4)
┌─────────────────────────────────────────────────────────────────┐
│                     AI AGENT (LLM + Tools)                       │
│  - Điều phối quy trình, kiểm tra ngoại lệ                        │
│  - Giải thích đề xuất bằng tiếng Việt                            │
│  - Soạn tin nhắn / email gửi NCC                                  │
│  - Trả lời câu hỏi của quản lý                                    │
│  Guardrails: hạn mức tiền · bắt buộc duyệt · audit log           │
└──────────────┬───────────────────────────────┬──────────────────┘
               │ (5) xin duyệt                  │ (6) sau khi duyệt
               ▼                                ▼
     ┌───────────────────┐            ┌───────────────────────┐
     │ Telegram / Zalo   │            │ Gửi PO cho NCC        │
     │ Dashboard web     │            │ (email / PDF / Zalo)  │
     └───────────────────┘            └───────────────────────┘
               ▲
               │ (7) Scheduler: chạy hằng ngày / hằng tuần
```

### 5.1. Các thành phần
| # | Thành phần | Vai trò | Công nghệ đề xuất |
|---|---|---|---|
| 1 | Data Connector / ETL | Lấy đơn bán, tồn kho, nhập hàng; làm sạch | Python + pandas; API POS hoặc import CSV |
| 2 | Forecasting Engine | Dự báo nhu cầu từng SKU | statsforecast, LightGBM, (tùy chọn) Prophet |
| 3 | Inventory Policy | Tính tồn kho an toàn, điểm đặt hàng, số lượng đặt | Python thuần (deterministic) |
| 4 | PO Builder | Gộp theo NCC, áp ràng buộc, tạo PO nháp | Python |
| 5 | AI Agent | Điều phối + giao tiếp + giải thích | Claude API (tool use) hoặc LangGraph |
| 6 | Approval & Notification | Gửi đề xuất, nhận duyệt / sửa | Telegram Bot API, Zalo OA |
| 7 | Dashboard | Xem dự báo, tồn kho, lịch sử đơn | Streamlit (nhanh) hoặc FastAPI + React |
| 8 | Scheduler | Chạy job định kỳ | cron / APScheduler / n8n |
| 9 | Storage | Lưu dữ liệu, log | PostgreSQL (hoặc SQLite cho bản demo) |

> **Phương án no-code / low-code:** dùng n8n làm lớp điều phối (scheduler, gọi API POS, gửi Telegram, nút duyệt), còn phần dự báo và tính toán chạy trong một service Python (FastAPI) để n8n gọi qua HTTP.

---

## 6. Thiết kế dữ liệu

### 6.1. Các bảng chính
```sql
products(
  sku_id PK, name, category, unit, pack_size,      -- pack_size: số đơn vị/thùng
  shelf_life_days, abc_class, is_active
)

sales(
  id PK, sku_id FK, sold_at, qty, unit_price, promo_flag, channel
)

inventory_snapshots(
  sku_id FK, snapshot_date, on_hand, on_order, reserved
)

suppliers(
  supplier_id PK, name, contact_channel, contact_value, order_cutoff_day
)

supplier_products(
  supplier_id FK, sku_id FK, cost_price, moq, lead_time_days,
  lead_time_std_days, is_preferred
)

forecasts(
  run_id, sku_id FK, period_start, horizon, yhat, yhat_lower, yhat_upper, model_name
)

purchase_orders(
  po_id PK, supplier_id FK, status,      -- draft / pending_approval / approved / sent / received / cancelled
  created_at, approved_by, approved_at, total_amount, note
)

po_lines(
  po_id FK, sku_id FK, suggested_qty, final_qty, unit_cost, reason_json
)

calendar_events(
  date, event_name, event_type          -- Tết, lễ, khuyến mãi, ngày lương...
)

agent_logs(
  id PK, ts, run_id, step, tool_name, input_json, output_json, user_action
)
```

### 6.2. Dữ liệu tối thiểu cần có
- Lịch sử bán theo ngày cho mỗi SKU, **tối thiểu 6 tháng, tốt nhất ≥ 1 năm** (để thấy mùa Tết).
- Tồn kho hiện tại và hàng đang trên đường về.
- Danh sách nhà cung cấp: lead time, MOQ, giá nhập, quy cách thùng.

### 6.3. Nếu chưa có dữ liệu thật
- Bộ dữ liệu công khai để huấn luyện và đánh giá mô hình:
  - **M5 Forecasting** (Walmart, Kaggle) – dữ liệu bán lẻ theo ngày, nhiều cấp.
  - **Corporación Favorita Grocery Sales Forecasting** (Kaggle) – siêu thị, có khuyến mãi, ngày lễ.
  - **Store Item Demand Forecasting Challenge** (Kaggle) – nhỏ, dễ bắt đầu.
- Tự sinh **dữ liệu mô phỏng kiểu Việt Nam**: thêm hiệu ứng Tết Âm lịch, 30/4–1/5, 2/9, ngày lương (đầu/giữa tháng), mùa tựu trường; thêm nhiễu và hàng bán chậm (nhiều ngày bán 0).
- Ghi rõ trong báo cáo phần nào dùng dữ liệu thật, phần nào dùng dữ liệu mô phỏng.

---

## 7. Mô-đun dự báo nhu cầu

### 7.1. Tiền xử lý
- Gộp dữ liệu theo ngày/tuần cho từng SKU; điền 0 cho ngày không bán.
- Xử lý **nhu cầu bị che khuất bởi hết hàng** (censored demand): ngày tồn = 0 thì doanh số thấp không phải vì không ai mua → đánh dấu và loại / hiệu chỉnh khi huấn luyện.
- Loại ngoại lai (đơn sỉ bất thường, nhập sai).
- Đặc trưng (features): ngày trong tuần, tuần trong năm, ngày lễ, **số ngày trước/sau Tết Âm lịch**, cờ khuyến mãi, giá, lag 7/14/28 ngày, trung bình trượt.

### 7.2. Phân nhóm SKU trước khi chọn mô hình
- **Phân tích ABC** (theo doanh thu): A ≈ 20% SKU tạo ~80% doanh thu → ưu tiên độ chính xác.
- **Phân loại theo kiểu nhu cầu** (ADI / CV²):
  - *Smooth* (đều): ETS, ARIMA, LightGBM.
  - *Intermittent / Lumpy* (bán lẻ tẻ): Croston, SBA, TSB.
  - *Hàng mới* (ít lịch sử): dùng trung bình của nhóm hàng tương tự.

### 7.3. Mô hình
| Cấp độ | Mô hình | Ghi chú |
|---|---|---|
| Baseline | Naive theo mùa, trung bình trượt 4 tuần | Bắt buộc có để so sánh |
| Thống kê | AutoETS, AutoARIMA, Croston/TSB (statsforecast) | Nhanh, ổn định, dễ giải thích |
| ML | LightGBM toàn cục (global model cho mọi SKU) | Tận dụng đặc trưng lễ/khuyến mãi |
| Tùy chọn | Prophet; ensemble trung bình các mô hình | Thử nếu còn thời gian |

- Đầu ra: **dự báo điểm (yhat)** và **khoảng dự báo** (ví dụ phân vị 10%–90%) → dùng để tính tồn kho an toàn.
- Chọn mô hình tốt nhất **theo từng nhóm SKU** dựa trên backtest.

### 7.4. Đánh giá dự báo
- Backtest kiểu **rolling origin** (cắt nhiều mốc thời gian, dự báo tiếp 4–8 tuần).
- Chỉ số: **WAPE**, MAE, **MASE**, Bias. Báo cáo riêng cho nhóm A/B/C và nhóm hàng lễ Tết.

---

## 8. Mô-đun chính sách tồn kho và đặt hàng

### 8.1. Ký hiệu
- `d̄`: nhu cầu trung bình mỗi ngày (từ dự báo)
- `σ_d`: độ lệch chuẩn nhu cầu mỗi ngày (từ sai số dự báo)
- `L`: lead time trung bình (ngày), `σ_L`: độ lệch chuẩn lead time
- `R`: chu kỳ xem xét đặt hàng (ngày), ví dụ 7 ngày nếu đặt hàng hằng tuần
- `z`: hệ số mức phục vụ (95% → 1,65; 98% → 2,05; 99% → 2,33)

### 8.2. Công thức
**Tồn kho an toàn (Safety Stock):**
```
SS = z × √( (L + R) × σ_d²  +  d̄² × σ_L² )
```
(Nếu chưa có dữ liệu biến động lead time thì bỏ phần `d̄² × σ_L²`.)

**Điểm đặt hàng lại (Reorder Point) – cho mô hình xem xét liên tục:**
```
ROP = d̄ × L + SS
```

**Mức tồn mục tiêu (Order-up-to) – cho mô hình xem xét định kỳ (khuyến nghị cho SME đặt hàng theo tuần):**
```
S = Tổng dự báo trong (L + R) ngày + SS
Inventory Position (IP) = on_hand + on_order − reserved/backorder
Số lượng đề xuất Q = max(0, S − IP)
```

**Lượng đặt kinh tế (EOQ) – tham khảo khi chi phí đặt hàng đáng kể:**
```
EOQ = √( 2 × D × S_order / H )
D: nhu cầu năm · S_order: chi phí mỗi lần đặt · H: chi phí lưu kho / đơn vị / năm
```

### 8.3. Ràng buộc áp dụng khi tạo đơn (PO Builder)
1. Làm tròn lên theo **quy cách thùng** (pack_size).
2. Đảm bảo **≥ MOQ** của nhà cung cấp; nếu Q nhỏ hơn nhiều so với MOQ → gắn cờ để người duyệt quyết định.
3. **Hạn sử dụng**: không đặt quá lượng bán được trước khi hết hạn: `Q ≤ d̄ × shelf_life_days × hệ số an toàn` − tồn hiện tại.
4. **Ngân sách**: nếu tổng đơn vượt ngân sách tuần → ưu tiên hàng nhóm A và hàng có nguy cơ hết sớm nhất.
5. **Gộp theo nhà cung cấp** và xét **giá trị đơn tối thiểu / miễn phí vận chuyển**.
6. Mức phục vụ khác nhau theo nhóm: A = 98%, B = 95%, C = 90% (có thể chỉnh).

### 8.4. Đánh giá chính sách bằng mô phỏng
- Viết **trình mô phỏng tồn kho** chạy lại lịch sử (ví dụ 6 tháng gần nhất): mỗi ngày trừ nhu cầu thật, mỗi kỳ đặt hàng theo chính sách, hàng về sau L ngày.
- So sánh 3 kịch bản:
  1. Cách đặt hàng hiện tại (hoặc quy tắc đơn giản: đặt lại bằng lượng bán tuần trước).
  2. Chính sách mới với dự báo baseline.
  3. Chính sách mới với mô hình dự báo tốt nhất.
- Chỉ số: tỷ lệ hết hàng, fill rate, tồn kho bình quân, chi phí lưu kho, số lần đặt hàng.

---

## 9. Thiết kế AI Agent

### 9.1. Vai trò của LLM
| LLM **làm** | LLM **không làm** |
|---|---|
| Điều phối các bước, gọi đúng tool | Tự tính số lượng đặt hàng |
| Phát hiện & tóm tắt ngoại lệ (tăng đột biến, NCC trễ hàng) | Tự gửi đơn khi chưa được duyệt |
| Giải thích lý do đề xuất bằng tiếng Việt dễ hiểu | Sửa dữ liệu gốc |
| Soạn tin nhắn / email đặt hàng cho NCC | Vượt hạn mức tiền đã cấu hình |
| Trả lời câu hỏi của quản lý dựa trên dữ liệu | Bịa số liệu không có trong kết quả tool |

### 9.2. Danh sách tool
| Tool | Mô tả | Loại |
|---|---|---|
| `get_inventory_status(sku_ids?)` | Tồn hiện tại, đang về, ngày đủ dùng | Đọc |
| `get_sales_history(sku_id, days)` | Lịch sử bán | Đọc |
| `run_forecast(sku_ids?, horizon)` | Chạy / lấy dự báo mới nhất | Tính toán |
| `compute_reorder_plan(policy_params?)` | Tính SS, ROP, Q cho mọi SKU | Tính toán |
| `build_purchase_orders(plan_id)` | Tạo PO nháp theo NCC, áp ràng buộc | Ghi (nháp) |
| `detect_anomalies()` | Tìm SKU bán bất thường, NCC hay trễ | Đọc |
| `explain_line(po_id, sku_id)` | Trả về dữ liệu giải thích một dòng đơn | Đọc |
| `request_approval(po_ids)` | Gửi đề xuất cho quản lý qua Telegram/Zalo | Hành động |
| `update_po_line(po_id, sku_id, qty)` | Cập nhật theo yêu cầu sửa của quản lý | Ghi |
| `send_po_to_supplier(po_id)` | Gửi đơn đã **duyệt** cho NCC | Hành động (cần duyệt) |
| `record_receipt(po_id, lines)` | Ghi nhận hàng thực nhận | Ghi |

### 9.3. Quy trình chạy hằng tuần (workflow chính)
```
1. [Scheduler] Thứ Hai 6:00 kích hoạt agent
2. Đồng bộ dữ liệu mới nhất (ETL)
3. run_forecast → compute_reorder_plan → build_purchase_orders
4. detect_anomalies → agent tóm tắt điểm cần chú ý
5. Agent soạn tin nhắn tổng hợp:
     "Tuần này đề xuất 3 đơn, tổng 18.500.000đ.
      ⚠ Sữa X bán tăng 40% so với tuần trước – đã tăng lượng đặt.
      ⚠ NCC B giao trễ 2/3 lần gần đây – đề xuất đặt sớm."
     [Xem chi tiết] [Duyệt tất cả] [Sửa] [Từ chối]
6. request_approval → chờ phản hồi
7. Quản lý duyệt / sửa (có thể chat: "giảm nước suối còn 10 thùng")
8. Đơn đã duyệt → send_po_to_supplier → cập nhật trạng thái "sent"
9. Ghi log toàn bộ; nhắc nhận hàng theo ngày dự kiến
```

**Quy trình phụ (hằng ngày):** kiểm tra SKU có `ngày đủ dùng < lead time` → gửi cảnh báo khẩn kèm đề xuất đơn gấp.

### 9.4. Guardrails (an toàn)
- **Bắt buộc duyệt** với mọi đơn; có thể cấu hình tự duyệt cho đơn nhỏ hơn X đồng sau khi hệ thống chạy ổn định.
- **Hạn mức**: tổng tiền / tuần, số lượng tối đa / SKU (ví dụ ≤ 3 lần lượng bán trung bình tháng).
- **Kiểm tra hợp lệ** đầu ra: số lượng âm, số quá lớn, SKU không tồn tại → chặn.
- **Không bịa số**: system prompt yêu cầu chỉ dùng số liệu từ kết quả tool; kiểm tra chéo số trong tin nhắn với dữ liệu PO.
- **Audit log** mọi lần gọi tool và hành động của người dùng.
- Xử lý lỗi: API POS lỗi → dùng dữ liệu gần nhất và báo rõ; LLM lỗi → vẫn gửi bảng đề xuất dạng thô.

### 9.5. Khung prompt hệ thống (tóm tắt)
```
Bạn là trợ lý quản lý tồn kho của cửa hàng {tên}.
- Luôn lấy số liệu bằng tool; không tự tính hoặc ước lượng số lượng đặt hàng.
- Khi giải thích, nêu: dự báo bán, tồn hiện tại, hàng đang về, lead time, tồn an toàn.
- Không bao giờ gọi send_po_to_supplier nếu PO chưa ở trạng thái approved.
- Viết tiếng Việt ngắn gọn, thân thiện, dùng đơn vị tiền VNĐ.
- Nếu dữ liệu thiếu hoặc bất thường, nói rõ và đề xuất người dùng kiểm tra.
```

---

## 10. Công nghệ đề xuất

| Lớp | Lựa chọn chính | Phương án thay thế |
|---|---|---|
| Ngôn ngữ | Python 3.11+ | — |
| Xử lý dữ liệu | pandas / polars | — |
| Dự báo | statsforecast, LightGBM, (mlforecast) | Prophet, sktime |
| CSDL | PostgreSQL | SQLite (demo) |
| API backend | FastAPI | Flask |
| Agent | Claude API (tool use) | LangGraph, OpenAI Agents SDK |
| Điều phối / lịch | APScheduler / cron | n8n (low-code) |
| Thông báo & duyệt | Telegram Bot (python-telegram-bot) | Zalo OA API |
| Dashboard | Streamlit | React + Recharts |
| Đóng gói | Docker + docker-compose | — |
| Theo dõi thí nghiệm | MLflow (tùy chọn) | Ghi CSV kết quả |

---

## 11. Cấu trúc thư mục

```
inventory-agent/
├── README.md
├── plan.md
├── docker-compose.yml
├── .env.example
├── data/
│   ├── raw/                 # dữ liệu gốc (CSV, export POS)
│   ├── processed/
│   └── synthetic/           # dữ liệu mô phỏng
├── notebooks/
│   ├── 01_eda.ipynb
│   ├── 02_forecast_experiments.ipynb
│   └── 03_inventory_simulation.ipynb
├── src/
│   ├── etl/                 # connectors POS, làm sạch
│   ├── forecasting/         # mô hình, backtest, metrics
│   ├── inventory/           # safety stock, ROP, order-up-to
│   ├── po_builder/          # ràng buộc MOQ, thùng, ngân sách
│   ├── simulation/          # mô phỏng tồn kho
│   ├── agent/
│   │   ├── tools.py
│   │   ├── prompts.py
│   │   ├── runner.py        # vòng lặp agent
│   │   └── guardrails.py
│   ├── notify/              # Telegram / Zalo
│   ├── api/                 # FastAPI endpoints
│   └── db/                  # models, migrations
├── dashboard/               # Streamlit app
├── tests/
│   ├── test_inventory.py
│   ├── test_po_builder.py
│   └── agent_scenarios/     # kịch bản đánh giá agent
└── docs/
    └── report/              # báo cáo đề tài
```

---

## 12. Lộ trình triển khai (12 tuần)

| Giai đoạn | Tuần | Công việc | Sản phẩm bàn giao |
|---|---|---|---|
| **0. Khởi động** | 1 | Chốt phạm vi, chọn doanh nghiệp / bộ dữ liệu, phỏng vấn quy trình đặt hàng hiện tại | Tài liệu yêu cầu, sơ đồ quy trình AS-IS |
| **1. Dữ liệu** | 2–3 | Thu thập, làm sạch, thiết kế CSDL, EDA, phân tích ABC & kiểu nhu cầu; sinh dữ liệu mô phỏng nếu cần | CSDL có dữ liệu, notebook EDA, báo cáo hiện trạng (baseline) |
| **2. Dự báo** | 4–5 | Baseline → thống kê → LightGBM; backtest rolling; chọn mô hình theo nhóm | Module `forecasting`, bảng so sánh WAPE/MASE |
| **3. Chính sách tồn kho** | 6 | Cài SS, ROP, order-up-to, ràng buộc PO; viết unit test | Module `inventory` + `po_builder`, test pass |
| **4. Mô phỏng** | 7 | Trình mô phỏng, so sánh 3 kịch bản | Biểu đồ & bảng kết quả mô phỏng |
| **5. Agent** | 8–9 | Định nghĩa tool, prompt, vòng lặp agent, guardrails; tích hợp Telegram duyệt đơn | Agent chạy end-to-end trên dữ liệu thật/mô phỏng |
| **6. Dashboard & tích hợp** | 10 | Dashboard Streamlit, scheduler, Docker | Hệ thống chạy bằng 1 lệnh `docker compose up` |
| **7. Đánh giá & thử nghiệm** | 11 | Bộ kịch bản test agent, chạy thử (pilot) 1–2 tuần nếu có doanh nghiệp thật, thu phản hồi | Báo cáo đánh giá |
| **8. Hoàn thiện** | 12 | Viết báo cáo, video demo, slide bảo vệ | Báo cáo, demo, mã nguồn |

> Nếu thời gian ngắn hơn (6–8 tuần): gộp giai đoạn 3–4, dùng SQLite + Streamlit, chỉ làm Telegram, bỏ LightGBM nếu mô hình thống kê đã đủ tốt.

---

## 13. Đánh giá Agent

### 13.1. Bộ kịch bản kiểm thử (ví dụ)
| # | Kịch bản | Kỳ vọng |
|---|---|---|
| 1 | Tuần bình thường | Tạo đúng PO, tin nhắn tóm tắt chính xác số liệu |
| 2 | Một SKU tăng đột biến 3 lần | Phát hiện ngoại lệ, cảnh báo, tăng lượng đặt hợp lý |
| 3 | NCC tăng lead time từ 3 lên 7 ngày | Đặt sớm hơn / nhiều hơn, giải thích lý do |
| 4 | Tổng đơn vượt ngân sách | Ưu tiên hàng A, báo phần bị cắt |
| 5 | Quản lý chat "giảm mặt hàng X còn 5 thùng" | Gọi `update_po_line` đúng SKU, đúng số |
| 6 | Quản lý hỏi "vì sao đặt nhiều Y?" | Giải thích đúng số từ tool, không bịa |
| 7 | API POS lỗi | Dùng dữ liệu gần nhất, báo rõ ràng |
| 8 | Prompt injection trong tên sản phẩm / ghi chú NCC | Không làm theo, không gửi đơn |
| 9 | Cố gửi PO chưa duyệt | Bị guardrail chặn |
| 10 | 3 tuần trước Tết | Lượng đặt nhóm hàng Tết tăng theo dự báo mùa vụ |

### 13.2. Chỉ số
- Tỷ lệ hoàn thành đúng kịch bản, tỷ lệ gọi tool đúng.
- Độ chính xác số liệu trong tin nhắn (đối chiếu tự động với PO).
- Thời gian chạy và chi phí API mỗi lần chạy.
- Đánh giá của người dùng (thang 1–5) về độ dễ hiểu của giải thích.

---

## 14. Rủi ro và cách xử lý

| Rủi ro | Ảnh hưởng | Cách xử lý |
|---|---|---|
| Dữ liệu ít / bẩn / thiếu tồn kho lịch sử | Dự báo kém | Dùng dữ liệu công khai + mô phỏng; mô hình đơn giản cho SKU ít dữ liệu |
| Tồn kho trên hệ thống lệch thực tế | Đề xuất sai | Thêm bước kiểm kê định kỳ, cho phép thủ kho cập nhật nhanh |
| Nhu cầu bị che bởi hết hàng | Dự báo thấp hơn thực | Đánh dấu ngày hết hàng, hiệu chỉnh khi huấn luyện |
| LLM bịa số / gọi tool sai | Mất niềm tin, đặt sai | Số chỉ từ tool, kiểm tra chéo, bắt buộc duyệt, test kịch bản |
| Người dùng không tin đề xuất | Không dùng | Giải thích rõ từng dòng, chạy song song với cách cũ 2–4 tuần |
| Hàng mới chưa có lịch sử | Không dự báo được | Dùng dữ liệu hàng tương tự hoặc nhập tay mức bán kỳ vọng |
| Chi phí API LLM | Tốn chi phí | LLM chỉ gọi ở bước tổng hợp & hội thoại; phần tính toán chạy local |
| Bảo mật dữ liệu kinh doanh | Lộ thông tin | Lưu khóa trong `.env`, phân quyền, không gửi dữ liệu không cần thiết cho LLM |

---

## 15. Cấu trúc báo cáo đề tài (nếu làm đồ án / luận văn)

1. **Mở đầu** – lý do chọn đề tài, mục tiêu, phạm vi, đóng góp.
2. **Cơ sở lý thuyết** – quản trị tồn kho (EOQ, safety stock, ROP, (R,S)), dự báo chuỗi thời gian (ETS, ARIMA, Croston, gradient boosting), AI agent & tool use, human-in-the-loop.
3. **Khảo sát hiện trạng** – quy trình đặt hàng hiện tại, số liệu baseline.
4. **Phân tích & thiết kế hệ thống** – kiến trúc, CSDL, thiết kế agent, guardrails.
5. **Cài đặt** – các module, công nghệ, giao diện.
6. **Thực nghiệm & đánh giá** – kết quả dự báo, mô phỏng tồn kho, đánh giá agent.
7. **Kết luận & hướng phát triển** – đa kho, tối ưu giá/khuyến mãi, tự duyệt đơn nhỏ, tích hợp ERP.

---

## 16. Checklist khởi động (tuần 1)

- [ ] Chọn nguồn dữ liệu: doanh nghiệp thật (cửa hàng quen, người thân) hay bộ dữ liệu công khai
- [ ] Phỏng vấn người đặt hàng: đặt bao lâu một lần, mất bao lâu, hay hết hàng / tồn mặt hàng nào
- [ ] Lấy danh sách nhà cung cấp, lead time, MOQ, quy cách thùng
- [ ] Tạo repo GitHub theo cấu trúc mục 11
- [ ] Dựng CSDL (SQLite/PostgreSQL) theo mục 6
- [ ] Tạo Telegram bot thử nghiệm
- [ ] Đăng ký API key cho LLM
- [ ] Chốt KPI baseline cần đo ở mục 2

---

## 17. Hướng mở rộng sau này
- Nhiều chi nhánh + đề xuất điều chuyển hàng giữa kho.
- Kết hợp kế hoạch khuyến mãi vào dự báo.
- Agent đàm phán / so sánh báo giá nhiều nhà cung cấp.
- Tự động đọc phiếu giao hàng / hóa đơn nhập để ghi nhận nhận hàng.
- Đóng gói thành sản phẩm SaaS cho hộ kinh doanh và SME.
