# Kaggle kernel: chạy kiểm thử + thực nghiệm cho dự án "AI Agent dự báo tồn kho & đặt hàng tự động".
# File này được sinh tự động bởi kaggle/build_kernel.py – mã nguồn dự án được nhúng (zip + base64) bên dưới.
import base64
import io
import os
import shutil
import subprocess
import sys
import time
import zipfile

MODE = "__MODE__"  # full | tests | quick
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


shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(RESULTS, exist_ok=True)
zipfile.ZipFile(io.BytesIO(base64.b64decode(PAYLOAD))).extractall(WORK)
print("Extracted project to", WORK, os.listdir(WORK))

try:  # Kaggle Secrets (tùy chọn): ANTHROPIC_API_KEY để chạy agent với Claude
    from kaggle_secrets import UserSecretsClient

    os.environ["ANTHROPIC_API_KEY"] = UserSecretsClient().get_secret("ANTHROPIC_API_KEY")
    print("ANTHROPIC_API_KEY: found in Kaggle Secrets")
except Exception:
    print("ANTHROPIC_API_KEY: not set → agent dùng chế độ offline theo luật")

sh(f"{sys.executable} -m pip install -q statsforecast anthropic fastapi httpx 'apscheduler<4' python-dotenv 2>&1 | tail -n 3")
sh(f"{sys.executable} -c \"import lightgbm, statsforecast, pandas, numpy; "
   f"print('lightgbm', lightgbm.__version__, 'statsforecast', statsforecast.__version__, 'pandas', pandas.__version__)\"")

status = {}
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
