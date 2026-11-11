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

MODE = "__MODE__"  # full | tests | quick | ui
UI_HOURS = float("__UI_HOURS__")  # chỉ dùng cho mode ui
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

            os.environ[secret] = UserSecretsClient().get_secret(secret)
            print(f"{secret}: found in Kaggle Secrets")
        except Exception:
            print(f"{secret}: not set")


shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(RESULTS, exist_ok=True)
zipfile.ZipFile(io.BytesIO(base64.b64decode(PAYLOAD))).extractall(WORK)
print("Extracted project to", WORK, os.listdir(WORK))

load_secrets(["DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY"])
if MODE == "ui":  # Telegram chỉ nạp ở mode ui để test/thực nghiệm không gửi tin thật
    load_secrets(["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_ALLOWED_USERS"])

sh(f"{sys.executable} -m pip install -q statsforecast anthropic fastapi httpx 'apscheduler<4' python-dotenv "
   f"streamlit 2>&1 | tail -n 3")
sh(f"{sys.executable} -c \"import lightgbm, statsforecast, pandas, numpy; "
   f"print('lightgbm', lightgbm.__version__, 'statsforecast', statsforecast.__version__, 'pandas', pandas.__version__)\"")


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
    os.environ["DB_PATH"] = f"{WORK}/data/inventory.db"
    os.environ["OUTBOX_DIR"] = f"{WORK}/data/outbox"
    res = f"{WORK}/docs/report/results"
    os.environ["RESULTS_DIR"] = res if os.path.isdir(res) else RESULTS
    sh(f"{sys.executable} -m src.cli init-demo")
    sh(f"{sys.executable} -m src.cli weekly")  # tạo sẵn đơn chờ duyệt để xem/duyệt trên UI

    procs = {"streamlit": _bg([sys.executable, "-m", "streamlit", "run", "dashboard/app.py",
                               "--server.port", "8501", "--server.address", "0.0.0.0", "--server.headless", "true",
                               "--server.enableCORS", "false", "--server.enableXsrfProtection", "false",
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
if MODE in ("full", "tests", "quick"):
    status["pytest"] = sh(f"{sys.executable} -m pytest -q -rA --durations=15 --junitxml={RESULTS}/pytest.xml",
                          log_file=f"{RESULTS}/pytest_output.txt")
if MODE in ("full", "quick"):
    extra = "--quick --sim-weeks 8 --skip-scenarios" if MODE == "quick" else ""
    status["experiments"] = sh(f"{sys.executable} -m src.experiments.run_all --out {RESULTS} {extra}",
                               log_file=f"{RESULTS}/experiments_log.txt")

with open(f"{RESULTS}/STATUS.txt", "w") as f:
    f.write(f"mode={MODE}\n")
    for k, v in status.items():
        f.write(f"{k}_exit_code={v}\n")
    f.write(f"elapsed_seconds={time.time() - t0:.0f}\n")
print(open(f"{RESULTS}/STATUS.txt").read())
shutil.rmtree(WORK, ignore_errors=True)
