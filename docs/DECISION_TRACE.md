# Theo dấu một quyết định đặt hàng

Mục tiêu của vòng demo này là lấy **một mã SKU và một mã PO**, rồi giải thích được lượng mua, người duyệt và lượng thực nhận. Dùng [DB demo riêng theo README](../README.md#2-mở-ui-trên-laptop); để trống thông tin Telegram và khóa API. Hệ thống có thể chạy quy trình mua bằng code khi thiếu LLM. Không dùng dữ liệu cửa hàng thật.

## 1. Từ nguy cơ thiếu hàng đến một dòng trong PO

1. Mở **Đơn đặt hàng**, chọn một đơn **Chờ duyệt** và chép mã PO cùng một SKU trong bảng. Chọn dòng có ít nhất hai thùng nếu muốn thử sửa lượng. Danh mục demo có thể giống nhau giữa các phiên, nhưng mã PO tạo mới mỗi lần.
2. Tìm cùng SKU trong **Tổng quan tồn kho** để xem tồn hiện có, đang về và thời gian chờ nhà cung cấp. Chuyển sang **Dự báo**, kiểm tra kỳ dự báo đầu tiên và đơn vị ghi trên biểu đồ. Đường nét đứt biểu diễn nhu cầu ước tính, không phải lượng cần mua.
3. Quay lại PO, mở **Vì sao đề xuất số lượng này?**. Kiểm tra ba đại lượng: vị thế tồn kho (tồn hiện có + đang về − đã giữ chỗ), mức tồn mục tiêu (nhu cầu trong thời gian chờ và chu kỳ đặt + tồn an toàn), và lượng cần trước ràng buộc. Lượng mua sau đó còn qua quy cách thùng, lượng mua tối thiểu, hạn dùng và ngân sách. Vì màn Dự báo cho xem lần dự báo gần nhất, khi đối chiếu một PO cũ hãy ưu tiên số liệu được lưu cùng dòng của PO.
4. Nếu sửa, nhập theo **số thùng**, không phải số chai/hộp. Mở lại bảng để phân biệt lượng đề xuất ban đầu với lượng chốt; kiểm tra giá trị đơn và **Lịch sử duyệt**. Thao tác sửa không đồng nghĩa duyệt hoặc gửi.

## 2. Ba trạng thái dễ nhầm

| Quan sát | Điều phải kiểm tra |
| --- | --- |
| Vừa bấm **Duyệt** | PO chuyển sang **Đã duyệt**; chưa có nghĩa là nhà cung cấp đã nhận. |
| Bấm **Gửi NCC** trên demo không có Telegram | Console có thể mô phỏng kênh nhận; PO chuyển sang **Đã gửi NCC** và lượng đang về tăng. Đối chiếu **Vận hành** và file TXT ở thư mục outbox demo; không suy ra đã gửi tin thật. Chỉ xuất TXT trong luồng không có xác nhận gửi thì PO vẫn **Đã duyệt**. |
| Ghi một đợt tại **Nhận hàng** | Nhập đúng lượng thực nhận theo **đơn vị lẻ**. Nhận một phần làm tăng tồn và giảm lượng đang về tương ứng; PO vẫn **Đã gửi NCC**. Chỉ khi nhận đủ mọi dòng mới chuyển **Đã nhận**. |

## 3. Đối chiếu giao diện với mã nguồn

| Tìm theo | Nối các dấu vết | Nơi xử lý |
| --- | --- | --- |
| SKU và ID lần dự báo | `forecast_runs.run_id → forecasts.run_id`; tham chiếu ngày dữ liệu, số tuần và fingerprint đầu vào | [Tiền xử lý](../src/forecasting/preprocess.py), [engine dự báo](../src/forecasting/engine.py), `InventoryService.run_forecast` |
| Dòng đơn mua | `purchase_orders.plan_id → reorder_plans.plan_id → forecast_runs.run_id`; `po_lines.reason_json` ghi lý do lúc lập đơn | [Chính sách tồn kho](../src/inventory/policy.py), [làm tròn và ràng buộc đơn](../src/po_builder/builder.py), `InventoryService.build_purchase_orders` |
| Duyệt, gửi, nhận | `po_events.po_id`, `dispatches.po_id`, `receipts.po_id`; truy nhập kho riêng theo `inventory_events.reference = receipts.receipt_id` | [Dịch vụ nghiệp vụ](../src/service.py), [lược đồ SQLite](../src/db/schema.py), [vai trò](../src/auth.py) |

Agent có thể giải thích hoặc **soạn phiếu**. Người có quyền phải kiểm tra trước/sau trước khi xác nhận; riêng duyệt PO là thao tác của quản lý. Để thấy quy tắc này ở cấp code, xem [kiểm thử phiếu](../tests/test_proposals.py) và [kiểm thử bảo toàn lượng nhận khi gửi lại phiếu](../tests/test_production_properties.py). Để hiểu điểm dự báo và các giới hạn của agent offline, xem [báo cáo kỹ thuật](BAO_CAO.md), không lấy một vòng demo làm phép đo tổng quát.
