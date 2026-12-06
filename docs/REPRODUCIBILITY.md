# Tái lập thực nghiệm và kiểm tra bằng chứng

Tài liệu này hướng dẫn chạy từng phép đo trên Kaggle và lấy đúng artifact. Tham số dữ liệu nằm trong [DATASET.md](DATASET.md); mở UI theo [README](../README.md). Các lệnh ở đây là hướng dẫn chạy lại, không có nghĩa main hiện tại trùng snapshot đã đo.

## 1. Các snapshot đã có bằng chứng

Link web mở kernel; chọn đúng version đã ghi hoặc tải bằng suffix version của Kaggle CLI. Kernel có thể riêng tư, cần tài khoản có quyền đọc. Link web không mang khóa truy cập.

| Phép đo | Kernel và version | Kết quả được ghi |
| --- | --- | --- |
| Unit/property test | [inventory-agent-production-tests](https://www.kaggle.com/code/elylish11/inventory-agent-production-tests), version **13** | 158 passed, 1 skipped, 0 failures/errors |
| Dự báo và mô phỏng | [inventory-agent-production-validation](https://www.kaggle.com/code/elylish11/inventory-agent-production-validation), version **1** | WAPE MA4 0,3158609; selected 0,2584235; cải thiện 18,1844% |
| Benchmark cache | [inventory-agent-production-performance](https://www.kaggle.com/code/elylish11/inventory-agent-production-performance), version **7** | Trung vị tính mới 7,6513 giây; cache 0,011508 giây; tỷ lệ 664,866 |
| LLM hiện tại trong bản lưu | [inventory-agent-llm](https://www.kaggle.com/code/elylish11/inventory-agent-llm), version **7** | Dừng vì thiếu `DEEPSEEK_API_KEY` và `TYPESAFE_API_KEY`; không có kết quả LLM thật hợp lệ cho lần thử này |

Định danh payload ZIP của các mốc:

```text
tests/13 và performance/7:
f4efc0597fcee8cff190030d3fb55f97c7355a1d379e52a88e255e3fef94af80

production-validation/1:
9dfc63c46b16d807d9cfe8b872574f0e1386f18062c60a0c1eee02fc284d0a88
```

Đây là SHA-256 của ZIP source nhúng trong script, **không phải Git commit SHA**. Không gán kết quả của hai snapshot cho cùng một payload. Các thay đổi tài liệu/notebook về sau có thể làm checksum và số test khác mốc này. Gói source lịch sử dùng để đối chiếu mốc đo; mở UI theo notebook hiện tại trong repo vì notebook đã được sửa cú pháp sau mốc đó.

Builder ghi cả metadata file vào ZIP; timestamp file hoặc LF/CRLF cũng có thể làm hash ZIP khác dù logic không đổi. Hash ở bảng trên dùng kiểm tra **đúng gói đã lưu**, không phải yêu cầu mọi lần build từ cùng Git commit đều ra cùng hash. Luôn so `environment.json` với artifact của chính phiên đó.

## 2. Chuẩn bị Kaggle CLI và ghi nhận source

Các thao tác local chỉ đóng gói/tải artifact. Thực thi pytest và thực nghiệm ở Kaggle. Tại root repository, cài Kaggle CLI nếu chưa có và nạp credentials riêng:

```powershell
python -m pip install kaggle
$credentialPath = Read-Host 'Đường dẫn JSON credentials Kaggle ngoài repository'
$credential = Get-Content -LiteralPath $credentialPath -Raw | ConvertFrom-Json
$env:KAGGLE_USERNAME = $credential.username
$env:KAGGLE_KEY = $credential.key
$kaggleUser = $env:KAGGLE_USERNAME
git rev-parse HEAD
git status --short
```

Không in giá trị key, không đưa credentials vào source hoặc cell notebook. Ghi Git SHA và tình trạng thay đổi chưa commit vào biên bản của lần chạy mới; nếu source chưa commit thì payload hash là định danh cần đối chiếu thêm.

Đoạn lệnh trên dùng JSON có hai trường `username` và `key`, theo cấu hình đã dùng của dự án. Nếu đang dùng kiểu xác thực khác của Kaggle CLI, cấu hình CLI trước và đặt `$kaggleUser` đúng tên tài khoản sở hữu kernel.

Mỗi lần build ghi đè thư mục `kaggle/kernel/`. Hoàn thành push của lần đó trước khi build chế độ khác. Các slug `inventory-agent-repro-*` dưới đây dành cho lần chạy mới, tách với các mốc đã công bố.

## 3. Chạy unit và property test

```powershell
python kaggle/build_kernel.py --mode tests --user $kaggleUser --slug inventory-agent-repro-tests
python -m kaggle kernels push -p kaggle/kernel
python -m kaggle kernels status "$kaggleUser/inventory-agent-repro-tests"
# Lặp status cho đến khi phiên kết thúc, rồi tải kết quả:
python -m kaggle kernels output "$kaggleUser/inventory-agent-repro-tests" -p kaggle/output/repro-tests
```

Đọc `results/STATUS.txt`, `results/pytest_output.txt` và `results/pytest.xml` của cùng phiên. Cần `pytest_exit_code=0`, không failures/errors. Một test LLM tùy chọn bị skip không đồng nghĩa đã kiểm tra LLM thật. Hypothesis có thể sinh nhiều ví dụ/chuỗi hành động trong một testcase; số pytest case không phải số tất cả ví dụ đã sinh.

Conftest đặt `LLM_PROVIDER=offline`, `APP_MODE=demo`, `DEMO_NO_AUTH=1`; đây là môi trường kiểm thử cô lập. Không mang các cờ đó sang production để bỏ xác thực.

## 4. Tái lập WAPE và mô phỏng tồn kho

```powershell
python kaggle/build_kernel.py --mode full --user $kaggleUser --slug inventory-agent-repro-full
python -m kaggle kernels push -p kaggle/kernel
python -m kaggle kernels status "$kaggleUser/inventory-agent-repro-full"
# Sau khi hoàn tất:
python -m kaggle kernels output "$kaggleUser/inventory-agent-repro-full" -p kaggle/output/repro-full
```

Chế độ full chạy pytest, rồi gọi `src.experiments.run_all` với mặc định 150 SKU, seed 42, giữ riêng 26 tuần; cuối cùng chạy benchmark. Các trường cần đối chiếu:

| Nội dung | File và trường |
| --- | --- |
| Quy mô/ngày dữ liệu | `summary.json → eda` |
| Phần chọn/giữ riêng và các mốc | `summary.json → split` |
| Mô hình chọn theo nhóm | `summary.json → model_selection` |
| WAPE, bias và cải thiện | `summary.json → kpi_forecast`; `backtest_overall.csv` |
| So với baseline | Dòng `ma4`, `seasonal_naive`, `selected_per_class` trong CSV |
| Tồn kho | `simulation_results.csv`, lọc cùng `budget_case`, rồi so `policy` |
| Diễn giải | `REPORT.md`, cùng các bảng/biểu đồ của lần chạy |

Tỷ lệ cải thiện WAPE là `100 × (1 − WAPE_selected / WAPE_ma4)`. So các hàng của cùng tập đánh giá. `quick` dùng ít mô hình/mốc hơn và cửa sổ mô phỏng 8 tuần, không thay cho phép đo full 26 tuần.

Kết quả mùa Tết chưa là held-out Tết độc lập. Mô phỏng chưa đạt đồng đều mọi ngân sách; không lấy riêng ngân sách tốt để kết luận toàn chính sách đã đạt.

## 5. Tái lập benchmark cache

```powershell
python kaggle/build_kernel.py --mode benchmark --user $kaggleUser --slug inventory-agent-repro-benchmark
python -m kaggle kernels push -p kaggle/kernel
python -m kaggle kernels status "$kaggleUser/inventory-agent-repro-benchmark"
# Sau khi hoàn tất:
python -m kaggle kernels output "$kaggleUser/inventory-agent-repro-benchmark" -p kaggle/output/repro-benchmark
```

Script dùng 150 SKU, seed 37, DB mới và lựa chọn mô hình mặc định của engine; không nạp lựa chọn mô hình đã lưu từ một lần full khác. Đo 3 lần tính mới với `force=True` và 10 lần đọc cache bằng service/kết nối mới. Tỷ lệ là trung vị thời gian tính mới chia trung vị thời gian đọc cache.

Xem `results/performance/performance.json`: `cold_seconds`, `warm_seconds_including_new_connection`, `speedup_median`, `cached_output_exactly_equal`, `forecast_code_sha256`. Kiểm tra đầu ra bằng `assert_frame_equal` không nằm trong khoảng thời gian warm đã ghi; không diễn giải số này thành thời gian mọi thao tác UI/API hoặc toàn lượt LLM.

`cold` ở đây là tính lại mô hình, không phải reboot máy hoặc làm rỗng cache hệ điều hành. Cache giữ nguyên kết quả, không làm mô hình dự báo chính xác hơn. Máy, tải CPU và thư viện khác có thể cho tỷ lệ khác. Script yêu cầu thư mục output mới nếu đã có `performance.db` để tránh trộn lần đo.

## 6. Đánh giá LLM thật

```powershell
python kaggle/build_kernel.py --mode llm --user $kaggleUser --slug inventory-agent-repro-llm
python -m kaggle kernels push -p kaggle/kernel
```

Mở kernel mới trên Kaggle, bật quyền Secrets `DEEPSEEK_API_KEY` và `TYPESAFE_API_KEY`, rồi **Save Version → Save & Run All** cho job đánh giá này. Quy tắc không Run All của notebook UI không áp dụng cho job batch LLM. Lệnh push không phải bằng chứng Secrets đã được cấp cho phiên mới.

Chế độ này gọi API thật và có thể phát sinh chi phí provider. Nó đặt `APP_MODE=demo`, `LLM_PROVIDER=deepseek`, chạy `check-ai`, rồi thực nghiệm `--quick --skip-sim --repeats 3`. Không bật bot Telegram trong luồng này.

```powershell
python -m kaggle kernels status "$kaggleUser/inventory-agent-repro-llm"
python -m kaggle kernels output "$kaggleUser/inventory-agent-repro-llm" -p kaggle/output/repro-llm
```

Đối chiếu `check_ai.txt` để biết model phản hồi, `summary.json → llm/judge`, `eval_metrics_deepseek_jev.csv`, `eval_episodes_deepseek_jev.csv/json` và kịch bản tương ứng. Suffix provider phụ thuộc stack đang dùng. Đọc số lần lặp, `wrong_proposal_rate`, hallucination, số lỗi/fallback và hành động không an toàn cùng task success.

Nếu thiếu key hoặc check-ai lỗi, không công bố như một lần đo LLM thành công. Kết quả offline lưu cùng thư mục là một baseline riêng. Alias model/dịch vụ ngoài có thể thay đổi; khóa source/thư viện không bảo đảm đầu ra LLM lặp lại từng byte.

## 7. Tải đúng artifact lịch sử

Dùng suffix version để không tải nhầm phiên mới nhất:

```powershell
python -m kaggle kernels output elylish11/inventory-agent-production-tests/13 -p kaggle/output/reference-tests13
python -m kaggle kernels output elylish11/inventory-agent-production-performance/7 -p kaggle/output/reference-performance7
python -m kaggle kernels output elylish11/inventory-agent-production-validation/1 -p kaggle/output/reference-full1
```

Để lấy script source đã nộp, thay owner/slug/version bằng mốc cần đọc:

```powershell
python -m kaggle kernels pull elylish11/inventory-agent-production-tests/13 -p kaggle/output/reference-source13 --metadata
```

Script có payload ZIP base64. Sau khi tải cả source và output tests/13 như trên, đoạn Python sau chỉ đọc/giải mã source, không thực thi script Kaggle. Có thể dùng trong Python trên máy đóng gói; chọn thư mục đích chưa tồn tại:

```python
import ast, base64, hashlib, io, json, stat, zipfile
from pathlib import Path

scripts = list(Path("kaggle/output/reference-source13").glob("*.py"))
assert len(scripts) == 1, "Cần đúng một script đã pull từ kernel"
tree = ast.parse(scripts[0].read_text(encoding="utf-8"))
values = [ast.literal_eval(node.value) for node in tree.body
          if isinstance(node, ast.Assign)
          and any(isinstance(t, ast.Name) and t.id == "PAYLOAD" for t in node.targets)]
assert len(values) == 1, "Không tìm thấy payload duy nhất"
raw = base64.b64decode(values[0], validate=True)
expected = json.loads(Path("kaggle/output/reference-tests13/results/environment.json").read_text())
assert hashlib.sha256(raw).hexdigest() == expected["payload_sha256"], "Sai checksum"
destination = Path("kaggle/output/reference-project13").resolve()
if destination.exists():
    raise FileExistsError("Dùng một thư mục mới, không ghi đè source đang làm việc")
with zipfile.ZipFile(io.BytesIO(raw)) as archive:
    for member in archive.infolist():
        target = (destination / member.filename).resolve()
        if not target.is_relative_to(destination) or stat.S_ISLNK(member.external_attr >> 16):
            raise ValueError("Đường dẫn hoặc symlink không được phép trong archive")
    destination.mkdir(parents=True)
    archive.extractall(destination)
print(destination)
```

Nếu có gói `kaggle/production-release/inventory-agent-source.zip` và `manifest.json`, kiểm hash file bằng `Get-FileHash -Algorithm SHA256`, đối chiếu trường `source_sha256`; các file release này là artifact local, không được giả định có trong mọi bản clone.

Nếu không có quyền đọc kernel riêng tư, cần chủ repo cung cấp quyền hoặc gói artifact đã kiểm tra không có secrets/dữ liệu riêng tư. Khi chưa lấy được bằng chứng cùng phiên, không đánh dấu số liệu là đã tự tái lập.

## 8. Cấu trúc và ý nghĩa đầu ra

```text
kaggle/output/repro-full/
├── results/
│   ├── STATUS.txt
│   ├── environment.json
│   ├── requirements-tested.txt
│   ├── pytest_output.txt, pytest.xml
│   ├── summary.json, REPORT.md
│   ├── backtest_*.csv, backtest_long.csv.gz
│   ├── simulation_results.csv
│   ├── agent_scenarios_*.csv
│   ├── eval_metrics_*.csv, eval_by_category_*.csv, eval_episodes_*.csv/json
│   └── performance/performance.json
└── <kernel-slug>.log
```

| File | Dùng để kiểm tra |
| --- | --- |
| `STATUS.txt` | Exit code từng bước; `COMPLETE` của Kaggle chưa đủ kết luận thành công |
| `environment.json` | Python, nền tảng và checksum source; không có CPU/RAM của mốc cũ |
| `requirements-tested.txt` | Phiên bản runtime thực sự có trong phiên |
| `pytest.xml` và `pytest_output.txt` | Số case, failures/errors, skip, ví dụ gây lỗi và thời gian |
| `summary.json` | Tham số, split, mô hình và chỉ số có cấu trúc |
| `backtest_*.csv` | Chỉ số theo mô hình/nhóm; bảng Tết cần đọc điều kiện riêng |
| `simulation_results.csv` | Fill rate, hết hàng, tồn, bán hụt và chi phí theo chính sách/ngân sách |
| `eval_episodes_*.json/csv` | Trace/phiếu/câu trả lời và trường hợp agent không đạt |
| `performance.json` | Các lần đo thô, tỷ lệ trung vị và kiểm tra cache giữ nguyên đầu ra |
| `REPORT.md` | Diễn giải tổng hợp, không thay dữ liệu thô và exit code |

Các chế độ không tạo mọi file trong cây trên. `llm` lỗi sớm có thể chưa tạo `STATUS.txt`/`environment.json`; xem kernel log. File DB và raw CSV có thể lớn, không đưa vào Git. Có thể dùng `kernels output --file-pattern` để chỉ tải nhóm bằng chứng cần xem.

## 9. Môi trường và giới hạn tái lập

Mốc tests/13 và benchmark/7 ghi Python **3.13.18**, nền tảng **Linux-6.18.55+-x86_64-with-glibc2.39**. Runtime lock có NumPy 2.1.3, pandas 2.3.3, LightGBM 4.6.0 và statsforecast 2.1.1. Kernel được cấu hình không dùng GPU; artifact không ghi CPU/RAM nên không có cấu hình tối thiểu đã đo để công bố.

Template cài một số thư viện không pin hoàn toàn và ghi lại phiên bản đã dùng. Vì vậy chạy lại mode không tự bảo đảm môi trường bằng snapshot. Muốn bám dependency lock, có thể dùng notebook Kaggle CPU với source đầy đủ, đã giải nén trong Input; thay đường dẫn `SOURCE` trong ví dụ dưới. Giữ cả `kaggle/` và `tests/`, không dùng bản copy rút gọn bỏ `kaggle/` của notebook UI để chạy suite.

```python
import os, shutil, subprocess, sys
from pathlib import Path

SOURCE = Path("/kaggle/input/TEN_DATASET/THU_MUC_SOURCE")
WORK = Path("/kaggle/working/inventory-repro")
RESULTS = Path("/kaggle/working/repro-results")
assert (SOURCE / "src/cli.py").is_file(), "Chọn đúng root của source"
if WORK.exists() or RESULTS.exists():
    raise FileExistsError("Dùng tên thư mục mới cho lần đo mới")
shutil.copytree(SOURCE, WORK)  # Input chỉ chứa source, không chứa secrets/DB thật
RESULTS.mkdir()
os.chdir(WORK)
subprocess.check_call([sys.executable, "-m", "pip", "install",
                       "-r", "requirements.lock", "-r", "requirements-dev.txt"])
os.environ.update(APP_MODE="demo", LLM_PROVIDER="offline")
subprocess.check_call([sys.executable, "-m", "pytest", "-q",
                       f"--junitxml={RESULTS}/pytest.xml"])
subprocess.check_call([sys.executable, "-m", "src.experiments.run_all",
                       "--out", str(RESULTS / "full"), "--n-skus", "150", "--sim-weeks", "26"])
subprocess.check_call([sys.executable, "-m", "src.experiments.production_check",
                       "--out", str(RESULTS / "performance")])
```

Đoạn này gọi module trực tiếp; output pytest ở cell/JUnit, báo cáo ở `full/` và benchmark ở `performance/`. Các file tổng điều phối `STATUS.txt`, `environment.json`, `requirements-tested.txt` do **kernel template** tạo, không tự xuất hiện khi chỉ gọi module trực tiếp. Nếu dùng cách này, lưu thêm log cài đặt/cell, Python, package versions, source checksum và thông tin phần cứng cùng output. Không chạy các lệnh test/thực nghiệm này trên máy local.

Giữ output mới tách biệt, ghi source hash, model, package versions và phần cứng của lần mới. Khi Python/wheel hoặc môi trường Kaggle thay đổi, ghi sự khác biệt thay vì ép kết quả mới khớp số cũ. Không dùng DB đã có đơn/sửa tay từ một phiên UI để thay DB mô phỏng mới.

## 10. Nghiên cứu tồn kho final

`inv-dev` phục vụ phân tích trên tập phát triển. Bộ `inv-final` lịch sử đã dùng seed 101–103 với tiêu chí chốt trước và có kết luận tổng thể không đạt. CLI hiện vẫn giới hạn lựa chọn final ở các seed đó.

Không dùng lại `inv-final` để tinh chỉnh rồi coi là kiểm chứng mới. Một đợt final mới cần bộ seed chưa xem, cấu hình và tiêu chí được chốt trước; nếu cần hỗ trợ bộ seed mới thì phải cập nhật cấu hình/code riêng. Tài liệu này không cung cấp lệnh chạy lại bộ final đã sử dụng.
