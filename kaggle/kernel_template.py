# Kaggle kernel: chạy kiểm thử + thực nghiệm (hoặc UI) cho dự án "AI Agent dự báo tồn kho & đặt hàng tự động".
# File này được sinh tự động bởi kaggle/build_kernel.py – mã nguồn dự án được nhúng (zip + base64) bên dưới.
import base64
import io
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
import hashlib
import json
import platform

MODE = "__MODE__"  # full | tests | quick | llm | ui | inv-dev | inv-final
UI_HOURS = float("__UI_HOURS__")  # chỉ dùng cho mode ui
SEEDS = "__SEEDS__"  # chỉ dùng cho mode inv-final; rỗng = tất cả
PAYLOAD = "__PAYLOAD__"

WORK = "/kaggle/working/inventory-agent"
RESULTS = "/kaggle/working/results"
t0 = time.time()


def sh(cmd, log_file=None):
    print(f"\n$ {cmd}", flush=True)
    p = subprocess.Popen(cmd, shell=True, cwd=WORK, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    out = []
    for line in p.stdout:
        print(line, end="", flush=True)
        out.append(line)
    p.wait()
    if log_file:
        with open(log_file, "w", encoding="utf-8") as f:
            f.write("".join(out))
    return p.returncode


def load_secrets(names):
    for secret in names:  # Kaggle Secrets (tùy chọn)
        try:
            from kaggle_secrets import UserSecretsClient

            os.environ[secret] = UserSecretsClient().get_secret(secret).strip()
            print(f"{secret}: found in Kaggle Secrets")
        except Exception:
            print(f"{secret}: not set")


shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(RESULTS, exist_ok=True)
zipfile.ZipFile(io.BytesIO(base64.b64decode(PAYLOAD))).extractall(WORK)
print("Extracted project to", WORK, os.listdir(WORK))

load_secrets(["DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY", "TYPESAFE_API_KEY"])
if MODE == "llm":  # dừng ngay nếu thiếu key, tránh tạo kết quả không dùng LLM thật
    os.environ['APP_MODE'] = 'demo'  # đánh giá trên dữ liệu synthetic, không phải ngày/tồn kho thật
    missing = [k for k in ("DEEPSEEK_API_KEY", "TYPESAFE_API_KEY") if not os.getenv(k)]
    if missing:
        raise SystemExit(f"THIẾU SECRETS: {', '.join(missing)}. Mở Edit → Add-ons → Secrets, thêm và tick chọn, "
                         "rồi Save Version → Save & Run All.")
    os.environ["LLM_PROVIDER"] = "deepseek"
if MODE == "ui":  # Telegram chỉ nạp ở mode ui để test/thực nghiệm không gửi tin thật
    load_secrets(["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_ALLOWED_USERS", "AUTH_USERS"])
if MODE in ('full', 'quick', 'tests', 'inv-dev', 'inv-final'):
    os.environ['APP_MODE'] = 'demo'
    os.environ['LLM_PROVIDER'] = 'offline'

sh(f"{sys.executable} -m pip install -q statsforecast anthropic fastapi httpx 'apscheduler<4' python-dotenv 'hypothesis>=6.100,<7' "
   f"streamlit 2>&1 | tail -n 3")
sh(f"{sys.executable} -c \"import lightgbm, statsforecast, pandas, numpy; "
   f"print('lightgbm', lightgbm.__version__, 'statsforecast', statsforecast.__version__, 'pandas', pandas.__version__)\"")

# Ghi môi trường thực sự đã chạy và toàn bộ phụ thuộc bắc cầu của requirements.
from importlib.metadata import distribution
from packaging.requirements import Requirement
pending = [Requirement(line.strip()) for line in open(f"{WORK}/requirements.txt") if line.strip() and not line.startswith('#')]
locked = {}
while pending:
    requirement = pending.pop()
    if requirement.marker and not requirement.marker.evaluate():
        continue
    package = distribution(requirement.name)
    name = package.metadata['Name']
    if name in locked:
        continue
    locked[name] = package.version
    pending.extend(Requirement(item) for item in package.requires or [])
with open(f'{RESULTS}/requirements-tested.txt', 'w') as output:
    output.write('\n'.join(f'{name}=={version}' for name, version in sorted(locked.items())) + '\n')
with open(f'{RESULTS}/environment.json', 'w') as output:
    json.dump({'python': platform.python_version(), 'platform': platform.platform(),
               'payload_sha256': hashlib.sha256(base64.b64decode(PAYLOAD)).hexdigest()}, output, indent=2)


# ============================================================================ UI: Streamlit + Telegram bot + tunnel
CLOUDFLARED_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"


def _bg(args, log_name):
    log = open(f"{RESULTS}/{log_name}", "w", encoding="utf-8")
    return subprocess.Popen(args, cwd=WORK, stdout=log, stderr=subprocess.STDOUT, text=True)


def _wait_http(url, timeout=120):
    end = time.time() + timeout
    while time.time() < end:
        try:
            urllib.request.urlopen(url, timeout=5)
            return True
        except Exception:
            time.sleep(2)
    return False


def _open_tunnel(port):
    """Quick tunnel Cloudflare (không cần tài khoản) → trả (process, URL public)."""
    cf = "/kaggle/working/cloudflared"
    if not os.path.exists(cf):
        urllib.request.urlretrieve(CLOUDFLARED_URL, cf)
        os.chmod(cf, 0o755)
    p = subprocess.Popen([cf, "tunnel", "--no-autoupdate", "--url", f"http://localhost:{port}"],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    found = threading.Event()
    box = {}

    def drain():  # đọc log liên tục để pipe không bị đầy
        with open(f"{RESULTS}/cloudflared.log", "w", encoding="utf-8") as log:
            for line in p.stdout:
                log.write(line)
                log.flush()
                m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
                if m and not found.is_set():
                    box["url"] = m.group(0)
                    found.set()

    threading.Thread(target=drain, daemon=True).start()
    found.wait(90)
    return p, box.get("url")


def _telegram(text):
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        return
    try:
        import json

        data = json.dumps({"chat_id": chat, "text": text}).encode()
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data,
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=15)
        print("Đã gửi link dashboard qua Telegram")
    except Exception as e:
        print("Không gửi được Telegram:", repr(e)[:200])


def run_ui():
    os.environ["APP_MODE"] = "demo"
    os.environ["DB_PATH"] = f"{WORK}/data/inventory.db"
    os.environ["OUTBOX_DIR"] = f"{WORK}/data/outbox"
    res = f"{WORK}/docs/report/results"
    os.environ["RESULTS_DIR"] = res if os.path.isdir(res) else RESULTS
    sh(f"{sys.executable} -m src.cli init-demo")
    sh(f"{sys.executable} -m src.cli weekly")  # tạo sẵn đơn chờ duyệt để xem/duyệt trên UI

    procs = {"streamlit": _bg([sys.executable, "-m", "streamlit", "run", "dashboard/app.py",
                               "--server.port", "8501", "--server.address", "0.0.0.0", "--server.headless", "true",
                               "--server.maxUploadSize", "10",
                               "--browser.gatherUsageStats", "false"], "streamlit.log")}
    if os.getenv("TELEGRAM_BOT_TOKEN"):  # scheduler + bot long polling (không cần tunnel)
        procs["scheduler"] = _bg([sys.executable, "-m", "src.scheduler"], "scheduler.log")
    if not _wait_http("http://localhost:8501/_stcore/health"):
        print(open(f"{RESULTS}/streamlit.log", encoding="utf-8").read()[-3000:])
        raise RuntimeError("Streamlit không khởi động được")

    tunnel, url = _open_tunnel(8501)
    procs["cloudflared"] = tunnel
    end = time.time() + UI_HOURS * 3600
    if url:
        with open("/kaggle/working/UI_URL.txt", "w") as f:
            f.write(url + "\n")
        print("\n" + "=" * 70 + f"\n  DASHBOARD: {url}\n  (chạy khoảng {UI_HOURS:g} giờ)\n" + "=" * 70, flush=True)
        _telegram(f"🛒 Dashboard tồn kho đang chạy trên Kaggle: {url}\n(khoảng {UI_HOURS:g} giờ)")
    else:
        print("Không lấy được URL tunnel – xem results/cloudflared.log", flush=True)

    try:
        while time.time() < end:
            time.sleep(60)
            dead = [k for k, p in procs.items() if p.poll() is not None]
            if dead:
                print("Tiến trình đã dừng:", dead, "– xem log trong", RESULTS, flush=True)
                if "streamlit" in dead or "cloudflared" in dead:
                    break
            if int(time.time() - t0) % 600 < 60:
                print(f"UI vẫn chạy ({(end - time.time()) / 60:.0f} phút còn lại) {url or ''}", flush=True)
    except KeyboardInterrupt:
        print("Dừng UI theo yêu cầu")
    finally:
        for p in procs.values():
            p.terminate()


status = {}
if MODE == "ui":
    run_ui()
if MODE in ("full", "tests", "quick", "inv-dev", "inv-final"):
    status["pytest"] = sh(f"{sys.executable} -m pytest -q -rA --durations=15 --junitxml={RESULTS}/pytest.xml",
                          log_file=f"{RESULTS}/pytest_output.txt")
if MODE == "llm":
    if sh(f"{sys.executable} -m src.cli check-ai", log_file=f"{RESULTS}/check_ai.txt"):
        raise SystemExit("check-ai lỗi: key không hợp lệ hoặc API không phản hồi – xem log phía trên")
    status["experiments"] = sh(f"{sys.executable} -m src.experiments.run_all --out {RESULTS} --quick --skip-sim --repeats 3",
                               log_file=f"{RESULTS}/experiments_log.txt")
if MODE in ("inv-dev", "inv-final") and status["pytest"] == 0:  # test lỗi thì không chạy thực nghiệm dài
    status["study"] = sh(f"{sys.executable} -m src.experiments.inventory_study --stage {MODE[4:]} --out {RESULTS}"
                         + (f" --seeds {SEEDS}" if SEEDS else ""),
                         log_file=f"{RESULTS}/study_log.txt")
if MODE in ("full", "quick") and status.get('pytest') == 0:
    extra = "--quick --sim-weeks 8 --skip-scenarios" if MODE == "quick" else ""
    status["experiments"] = sh(f"{sys.executable} -m src.experiments.run_all --out {RESULTS} {extra}",
                               log_file=f"{RESULTS}/experiments_log.txt")
if MODE == 'benchmark' or (MODE in ('full', 'quick') and status.get('pytest') == 0):
    status['performance'] = sh(f'{sys.executable} -m src.experiments.production_check --out {RESULTS}/performance',
                              log_file=f'{RESULTS}/performance_log.txt')

with open(f"{RESULTS}/STATUS.txt", "w") as f:
    f.write(f"mode={MODE}\n")
    for k, v in status.items():
        f.write(f"{k}_exit_code={v}\n")
    f.write(f"elapsed_seconds={time.time() - t0:.0f}\n")
print(open(f"{RESULTS}/STATUS.txt").read())
shutil.rmtree(WORK, ignore_errors=True)
