# Chức năng và hướng dẫn sử dụng giao diện

Giao diện Streamlit dùng để xem tồn kho, kiểm tra đề xuất, duyệt/gửi đơn và nhận hàng. Để khởi động, chọn [chạy trên laptop](../README.md#2-mở-ui-trên-laptop) hoặc [chạy trên Kaggle](../README.md#3-mở-ui-trên-kaggle). Cấu trúc kỹ thuật nằm trong [ARCHITECTURE.md](ARCHITECTURE.md).

## 1. Đăng nhập và nhận biết phiên làm việc

Nhập tài khoản/mật khẩu đã cấu hình trong `AUTH_USERS`. Tài khoản mặc định không được tự tạo trong production. Chế độ demo bỏ đăng nhập chỉ có hiệu lực khi người chạy chủ động đặt cả `APP_MODE=demo` và `DEMO_NO_AUTH=1`.

Sau đăng nhập, đối chiếu **tên cửa hàng** ở thanh bên và **Ngày tham chiếu** ở đầu màn hình. Khi chưa có giao dịch bán, hệ thống có thể lấy ngày hiện tại; đó không phải bằng chứng dữ liệu đã được đồng bộ.

Trong thanh bên, kiểm tra:
- **AI** hoặc cảnh báo thiếu LLM: thiếu key thì chat không hoạt động, việc tính đơn vẫn có luồng dự phòng bằng code.
- **Người thao tác**: danh tính đã đăng nhập, không còn là ô tự nhập tên.
- **Màn hình**: các mục được chia vào **Kho & mua hàng**, **Quản trị**, **Phân tích & trợ lý**. Bạn chỉ thấy màn hình được cấp quyền. Phiên hết hạn sau tối đa một giờ; nút **Đăng xuất** có ở phiên đăng nhập thường.

Demo dùng lịch sử mô phỏng nên ngày dữ liệu/ngày giao có thể khác ngày thực tế. Nếu đã cấu hình bot và NCC Telegram hợp lệ thì thao tác gửi có thể gửi thật; để trống token khi chỉ muốn thử giao diện cô lập.

## 2. Màn hình và quyền sử dụng

Phông chữ theo hệ thống, ưu tiên `system-ui` rồi Segoe UI và Noto Sans. Nút chính dùng màu than `#25282d` và bo 6 px; khung bảng và biểu mẫu bo 8 px. Hai mức bo giúp phân biệt nút với vùng dữ liệu, tham khảo cách phân cấp [bo góc trong Adobe Spectrum](https://spectrum.adobe.com/foundations/styles/object-styles/rounding).

| Màn hình | Mục đích | Người được xem hoặc thao tác |
| --- | --- | --- |
| Tổng quan tồn kho | Xem tồn, hàng đang về và nguy cơ thiếu | Mọi vai trò |
| Dự báo | Xem lịch sử nhu cầu, dự báo và backtest có sẵn | Mọi vai trò |
| Đơn đặt hàng | Tạo đợt, xem/sửa, duyệt/từ chối và gửi | Mọi vai trò xem; `buyer`/`manager` sửa/chạy; `manager` duyệt/gửi |
| Nhận hàng | Nhập số lượng thực nhận từng đợt | `warehouse`, `manager` |
| Dữ liệu | Nhập và cập nhật CSV | `manager` |
| Vận hành | Theo dõi job, đồng bộ, Telegram và đối soát gửi | `manager` |
| Cấu hình | Chính sách, NCC, giá/quy cách/lead time | `manager` |
| Nhật ký agent | Xem công cụ, lỗi và lịch sử hành động | `manager` |
| Đánh giá hệ thống | Xem các bảng/biểu đồ thực nghiệm lưu sẵn | Mọi vai trò |
| Chat thử | Hỏi trợ lý và xem phiếu đề xuất | `buyer`, `manager`; quyền xác nhận tùy loại phiếu |

Nút bị khóa khi tài khoản thiếu quyền hoặc trạng thái đơn chưa phù hợp. Không đổi tên người thao tác để vượt quyền.

## 3. Luồng sử dụng hằng ngày

1. Kiểm tra cửa hàng và **Ngày tham chiếu**. Nếu dữ liệu cũ, quản lý kiểm tra nguồn và nhập CSV mới.
2. Mở **Tổng quan tồn kho**. Tại **Ưu tiên xử lý**, chọn **Lọc hàng sắp hết** rồi xem tồn và lượng đang về của từng SKU.
3. Mở **Đơn đặt hàng**, xử lý các đơn đang mở trước khi tạo đợt mới.
4. Kiểm tra đề xuất, sửa số lượng nếu cần; quản lý duyệt rồi gửi.
5. Nếu kết quả gửi chưa rõ, xử lý tại **Vận hành**, tránh gửi trùng.
6. Khi hàng về, thủ kho dùng **Nhận hàng** để ghi từng lần giao.
7. Tra lịch sử và nhật ký khi có sai lệch; điều chỉnh cấu hình chỉ khi có căn cứ nghiệp vụ.

## 4. Tổng quan tồn kho

Trong **Tình hình toàn cửa hàng**, bốn chỉ số là số SKU, số SKU sắp hết, số SKU cần theo dõi và số đơn chờ duyệt. Chúng **không đổi** khi lọc danh sách bên dưới.

Tại **Tra cứu mặt hàng**, nhập mã hoặc tên (có thể gõ không dấu), rồi lọc **Nhóm hàng** và **Trạng thái**. Bảng ưu tiên mã có ít ngày đủ bán nhất. Nếu thấy thông báo không có kết quả, thử **Xóa bộ lọc** trước khi kết luận thiếu dữ liệu. Ghi lại SKU, bấm **Xem dự báo nhu cầu** rồi chọn lại mã đó; nút tắt chỉ chuyển màn hình, không tạo dự báo mới.

[Xem ảnh chụp Tổng quan tồn kho](media/inventory-overview.webp): mỗi hàng việc ưu tiên có một trạng thái và nút tương ứng, trước phần chỉ số và tra cứu (demo 30 SKU, seed 42).

| Trường hoặc trạng thái | Cách hiểu |
| --- | --- |
| Tồn | Số lượng hiện có theo snapshot đang sử dụng |
| Đang về | Lượng trong các đơn đã gửi chưa nhận hết |
| Bán TB/ngày | Doanh số trung bình 28 ngày để đánh giá mức đủ dùng |
| Số ngày đủ bán | Tồn chia cho mức bán trung bình; không phải cam kết ngày hết hàng |
| Lead time | Thời gian giao hiệu lực của NCC |
| Sắp hết | Số ngày đủ bán nhỏ hơn lead time |
| Cần theo dõi | Chưa sắp hết nhưng nhỏ hơn lead time cộng chu kỳ đặt |
| Không bán | Không tính được số ngày đủ bán do mức bán trung bình bằng 0; cần xem thêm lịch sử |

Nếu chưa có dữ liệu nguồn dù không lọc, quản lý kiểm tra danh mục, bán hàng và tồn kho tại **Dữ liệu**. Thông tin thiếu không nên được diễn giải thành cửa hàng chắc chắn có tồn bằng 0.

## 5. Dự báo

1. Chọn **Mặt hàng** theo mã/tên.
2. Nếu đã có dự báo, **Kỳ dự báo đầu tiên** cho biết đơn vị, dự báo điểm, khoảng 10–90% và số tuần. Khoảng này thể hiện độ bất định, không bảo đảm doanh số thực sẽ nằm trong khoảng.
3. **Nhu cầu theo tuần** đặt lịch sử đã hiệu chỉnh (đường liền) cạnh dự báo đã lưu (đường nét đứt). Xem số cụ thể ở **Bảng dự báo theo tuần** hoặc **Số liệu lịch sử theo tuần**.
4. Nếu có tệp thực nghiệm, mở **Backtest trong bộ kết quả thực nghiệm** rồi chọn mô hình. Biểu đồ quá khứ dùng dữ liệu của tệp, tách khỏi biểu đồ cửa hàng. **Sai số backtest toàn bộ SKU** không phải sai số riêng của SKU đang xem.

Lịch sử nhu cầu có hiệu chỉnh ngày hết hàng; không đồng nhất với doanh số thuần xuất từ POS. Muốn tạo dự báo/đơn mới, dùng nút chạy quy trình tại **Đơn đặt hàng**. Việc đổi mặt hàng để xem biểu đồ không tự tạo thêm đơn.

## 6. Đơn đặt hàng

### Tạo và tìm đơn

Nhấn **Chạy quy trình đặt hàng tuần ngay** nếu có quyền. Chờ thông báo hoàn thành và xem các đơn được nhóm theo NCC. Hệ thống chặn tạo đợt mới nếu còn đơn nháp/chờ duyệt/đã duyệt chưa xử lý; không bấm liên tục để cố vượt chặn.

Ba chỉ số ở đầu **Danh sách đơn** cho biết có bao nhiêu đơn chờ duyệt, đã duyệt chưa gửi và đã gửi nhưng chưa nhận đủ, tính trên toàn bộ danh sách. Bộ lọc **Trạng thái** mặc định chỉ chọn nháp, chờ duyệt và đã duyệt. Muốn xem đơn đã gửi/đã nhận/đã hủy, thêm trạng thái tương ứng. Chọn mã ở **Xem chi tiết đơn** để kiểm tra đúng PO.

### Kiểm tra và sửa

Trong **Chi tiết đơn**, kiểm tra nhà cung cấp, trạng thái, giá trị, ngày dự kiến giao và từng dòng. Đối chiếu lượng đề xuất với lượng chốt theo đúng đơn vị và quy cách thùng; mở **Vì sao đề xuất số lượng này?** để xem tồn an toàn, mức tồn mục tiêu và nhu cầu trong thời gian chờ. Mục các mặt hàng bị chặn (nếu có) thuộc kế hoạch gần nhất, không chỉ riêng PO được chọn.

Dãy bước ngay dưới mã đơn cho biết đơn đang ở đâu: lập, duyệt, gửi nhà cung cấp hay nhận đủ. Đây là chỉ báo trạng thái; bấm nút trong **Xử lý đơn** mới thực hiện thao tác theo quyền. [Xem ảnh chi tiết của đơn chờ duyệt](media/inventory-purchase-order.webp) trong cùng bản demo.

Để sửa đơn nháp/chờ duyệt:

1. Mở **Sửa số lượng**, chọn **Dòng** đúng SKU.
2. Nhập **Số thùng**; đây không phải số đơn vị lẻ. Kiểm tra quy cách của mặt hàng.
3. Bấm **Lưu**, đọc thay đổi cũ → mới và tổng tiền mới.

Số âm, vượt ngân sách/giới hạn hoặc thay đổi không hợp lệ sẽ bị chặn. Đơn đã duyệt không còn phần sửa. Nếu đề xuất bị chặn do hạn dùng/quy cách, cần kiểm tra điều kiện NCC; không tự nới giới hạn chỉ để tạo được đơn.

### Duyệt và gửi

- **Duyệt**: chỉ quản lý, xác nhận nội dung đang xem; chưa gửi NCC.
- **Từ chối**: hủy đơn còn được phép hủy; đơn đã gửi/đã nhận không dùng nút này.
- **Gửi NCC**: chỉ bật khi đơn đã duyệt và tài khoản có quyền gửi.

Nếu có Telegram thật, NCC phải khai `contact_channel=telegram`, `contact_value` là chat ID số, và bot có quyền gửi vào chat đó. Nếu chỉ xuất TXT, thông báo là chưa gửi và PO vẫn đã duyệt. Demo dùng console có thể mô phỏng gửi; không coi đó là xác nhận NCC thật nhận đơn.

Xem **Lịch sử duyệt** và phần **Chi tiết đối soát và số liệu trước/sau** để tra ai đã làm gì. Nếu nội dung đơn đổi sau lúc mở trang, đọc lại bản mới trước khi duyệt.

## 7. Nhập CSV

Màn hình **Dữ liệu** dành cho quản lý. Mỗi lần chọn một loại bảng và một file CSV UTF-8, tối đa 10 MB.

### Thứ tự và cấu trúc file

| Thứ tự | Loại dữ liệu | Cột bắt buộc | Cột bổ sung thường dùng |
| --- | --- | --- | --- |
| 1 | `products` | sku_id, name, category, unit, pack_size, shelf_life_days, unit_price | abc_class, is_active |
| 2 | `suppliers` | supplier_id, name, contact_channel, contact_value | order_cutoff_day, min_order_value, note |
| 3 | `supplier_products` | supplier_id, sku_id, cost_price, moq, lead_time_days | lead_time_std_days, is_preferred |
| 4 | `sales` | id, sku_id, sold_at, qty, unit_price | promo_flag, channel |
| 5 | `inventory_snapshots` | sku_id, snapshot_date, on_hand | reserved; on_order chỉ chấp nhận 0 hoặc bỏ cột |

SKU/NCC tham chiếu phải có trong danh mục. Ngày dùng dạng `YYYY-MM-DD`, số thập phân dùng dấu chấm, không chèn dấu phân cách hàng nghìn hoặc ký hiệu `đ` vào ô số. `pack_size` là số nguyên dương; `promo_flag` là 0/1.

Ví dụ bán hàng cho SKU đã có trong danh mục:

```csv
id,sku_id,sold_at,qty,unit_price,promo_flag,channel
GD000001,SKU0001,2026-12-06,4,12000,0,store
GD000002,SKU0001,2026-12-06,2,12000,0,store
```

Ví dụ tồn kho:

```csv
sku_id,snapshot_date,on_hand,reserved
SKU0001,2026-12-06,48,0
```

Thay ngày/SKU/giá/lượng bằng dữ liệu nguồn thực tế. Production yêu cầu dữ liệu bán gần ngày vận hành để lập đơn mới.

### Áp dụng file

1. Chọn đúng **Loại dữ liệu**, tải file.
2. Xem số dòng và tối đa 30 dòng xem trước. Kiểm tra nguồn, đơn vị, mã hàng và ngày.
3. Tích ô xác nhận đã kiểm tra nội dung.
4. Bấm **Kiểm tra và nhập**, đọc thông báo số dòng cập nhật hoặc lỗi.

File có dòng sai bị từ chối trước khi áp dụng thay đổi của file đó; sửa file rồi nhập lại. Nhiều file được nhập riêng, không phải một giao dịch chung cho cả năm bảng.

`sales.id` phải giữ nguyên giữa các lần export. Nhập lại cùng ID cập nhật giao dịch đó, không tạo giao dịch mới; mã có số 0 đầu được giữ như chuỗi. Không trộn hai nguồn độc lập có cùng bộ ID vào kênh CSV mặc định.

Snapshot cùng SKU/ngày có thể được cập nhật. Đó phải là kiểm đếm đúng thời điểm, đã bao gồm lượng nhận kho trước kiểm đếm. Không nhập lượng đang về từ file để cộng lại lần nữa; hệ thống lấy phần này từ PO. Trả hàng âm chưa được hỗ trợ trong luồng nhập hiện tại.

## 8. Nhận hàng

1. Mở **Nhận hàng**, chọn **Đơn đang giao**. Chỉ các đơn `sent` xuất hiện.
2. Tại **Tiến độ nhận hàng**, xem số dòng hoàn tất; đối chiếu **Đã đặt**, **Đã nhận**, **Còn phải nhận** và **Đơn vị** theo từng SKU. Không cộng những dòng bán bằng các đơn vị khác nhau.
3. Điền **Nhận lần này** theo đơn vị lẻ ghi trong bảng, không phải mặc định theo thùng.
4. Bấm **Xác nhận nhập kho** và kiểm tra thông báo.

Ví dụ đặt 100 hộp, lần đầu nhận 60: nhập 60, không nhập 100. Lần sau nhận 40: nhập 40, không nhập tổng cộng 100. Dòng để 0 vẫn chờ giao. Không được nhận vượt lượng còn lại của đơn.

Nhận thiếu làm tăng tồn thực tế và giảm đúng phần đang về; PO vẫn **Đã gửi NCC** để tiếp tục nhận. Nhận đủ mọi dòng mới chuyển **Đã nhận**. Mã phiếu giúp request lặp không cộng tồn hai lần; sau thao tác vẫn nên đối chiếu thực tế và lịch sử.

## 9. Vận hành và đối soát gửi

Màn hình quản lý hiển thị các lần chạy, lịch sử đồng bộ, update Telegram và lần gửi PO.

| Trạng thái gửi | Cách xử lý |
| --- | --- |
| `exported` | Mới xuất file, chưa xác nhận đã gửi; gửi bằng kênh phù hợp hoặc đối soát sau khi gửi thủ công |
| `sending` | Đang chờ phản hồi; không bấm gửi lại. Hệ thống chặn đối soát trong 5 phút đầu |
| `unknown` | Chưa xác định kết quả, thường do lỗi kết nối; kiểm tra với NCC/kênh gửi trước |
| `failed` | Lỗi được ghi nhận; sửa nguyên nhân rồi gửi lại từ Đơn đặt hàng nếu PO còn được phép |
| `sent` | Kênh đã chấp nhận hoặc có đối soát xác nhận đã gửi; chưa chứng minh NCC đã đọc |

Khi đối soát, chọn đúng PO, chọn kết quả đã kiểm tra, nhập **Bằng chứng hoặc ghi chú liên hệ NCC**, rồi lưu. Chỉ chọn **Chưa nhận được đơn** khi đã có căn cứ; việc NCC chưa đọc tin không đồng nghĩa dịch vụ chưa gửi.

Job lỗi/đang chạy cần được kiểm tra với lịch sử PO trước khi kích hoạt lại. Màn hình này không có nút tự sửa mọi job bị kẹt hoặc hoàn tác đơn đã gửi.

## 10. Cấu hình

Quản lý có thể lưu ngân sách tuần, chu kỳ đặt, giới hạn số lượng theo bán trung bình tháng, mức phục vụ A/B/C và hệ số an toàn hạn dùng. Đây là tham số nghiệp vụ, không phải nút đảm bảo đạt KPI.

Các bảng NCC và hàng–NCC cho sửa thông tin liên hệ, giá, MOQ, lead time, quy cách thùng và hạn dùng. Dùng nút lưu tương ứng; không sửa mã định danh đã khóa. Tạo mới danh mục qua **Dữ liệu**.

Một thùng 24 hộp phải được khai đúng là 24; sai quy cách có thể làm sai số lượng mua dù số thùng đúng. Chỉ đổi giá/lead time/hạn dùng khi có thông tin thực tế. Khi thay điều kiện quan trọng, kiểm tra lại các đơn đang mở và các phiếu cũ.

## 11. Nhật ký và đánh giá

**Nhật ký agent** cho xem lần chạy, yêu cầu, công cụ, lỗi/guardrail và hành động người dùng. Dùng mã PO/SKU hoặc lần chạy để đối chiếu; đây là màn hình kỹ thuật dành cho quản lý.

**Đánh giá hệ thống** có bốn tab: Dự báo, Mô phỏng tồn kho, Metric agent và Kịch bản agent. Các bảng/biểu đồ được đọc từ file trong `RESULTS_DIR`, không phải thí nghiệm mới được chạy khi mở tab. Trong **Mô phỏng tồn kho**, dùng **Ngân sách mô phỏng mỗi tuần** để không so hai chính sách dưới hai hạn mức khác nhau. Trong tab agent, hậu tố `offline` chỉ kết quả của bộ theo luật, không phải LLM thật. Mỗi nhóm bảng ghi nguồn; phần thiếu tệp không có nghĩa điểm bằng 0.

Bảng mùa Tết trong tab Dự báo lấy kết quả từ giai đoạn chọn mô hình, không phải đánh giá Tết độc lập. Nếu chưa có file kết quả, giao diện báo thiếu dữ liệu; việc này không đồng nghĩa phần quản lý đơn hàng bị hỏng.

Muốn hiểu nên kết luận gì từ các con số trên màn hình, đọc [báo cáo kỹ thuật](BAO_CAO.md). Để biết dữ liệu dùng seed nào và cách chia tập, đọc [DATASET.md](DATASET.md). Để tự chạy/tải lại số liệu thay cho chỉ xem bảng lưu sẵn, dùng [REPRODUCIBILITY.md](REPRODUCIBILITY.md).

## 12. Chat và Telegram

Ví dụ câu hỏi: `Mặt hàng nào sắp hết?`, `Vì sao đặt nhiều <tên hàng>?`. Yêu cầu thay đổi cần nêu rõ PO/SKU và đơn vị, ví dụ `Giảm <tên hàng> trong đơn <PO> còn 2 thùng`.

Khi có phiếu:

1. Đọc thay đổi cũ → mới do hệ thống tạo.
2. So với **Bạn đã nói**, ngữ cảnh và **Trợ lý hiểu là**.
3. Đọc cảnh báo; không có cảnh báo không bảo đảm hiểu đúng.
4. Nếu đúng và có quyền, bấm **Xác nhận**; nếu sai, bấm **Hủy phiếu** và diễn đạt lại.

Chưa bấm xác nhận thì dữ liệu chưa đổi. Với câu mơ hồ hoặc phủ định như `đừng giảm`, hủy mọi phiếu không đúng ý; không bấm xác nhận chỉ vì trợ lý trả lời tự tin. Agent không tự duyệt PO; dùng nút duyệt của quản lý.

Telegram có `/donhang`, `/tonkho`, `/chay`, `/help` và nút xem/sửa/duyệt/từ chối/gửi. Chỉ ID số được cấu hình mới được thao tác; nếu chat quản lý là nhóm, phải liệt kê ID người trong `TELEGRAM_ALLOWED_USERS`. Chỉ chạy một bot long polling cho mỗi token, tránh mở đồng thời scheduler trên laptop và Kaggle.

## 13. Checklist thử một vòng giao diện

- Đăng nhập đúng vai trò; kiểm tra trang/nút không được cấp quyền bị ẩn hoặc khóa.
- Lọc tồn kho và chọn một SKU để xem dự báo.
- Ghi mã PO/SKU; sửa một đơn chờ duyệt, kiểm tra tổng tiền và lịch sử.
- Duyệt rồi gửi bằng môi trường/kênh thử nghiệm; kiểm tra trạng thái và lượng đang về.
- Thử nhận một phần rồi nhận phần còn lại, đối chiếu tồn và trạng thái.
- Nhập lại một CSV cùng ID, xác nhận không nhân đôi giao dịch; thử file lỗi và kiểm tra dữ liệu cũ giữ nguyên.
- Thử hủy/xác nhận phiếu chat và một câu phủ định; kiểm tra số lượng thực tế trong đơn.
- Lưu ảnh, mã PO/SKU và thông báo thực tế nếu có lỗi. Với thao tác gửi thật, luôn đối soát ở chat NCC thử nghiệm.
