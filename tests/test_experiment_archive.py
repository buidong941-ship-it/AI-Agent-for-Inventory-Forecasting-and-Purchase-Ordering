"""Read-only consistency checks for the experiment evidence shipped with the repo."""

import hashlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = Path(__file__).with_name("fixtures") / "experiment_archive.json"


@pytest.fixture(scope="module")
def manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def archive(manifest):
    path = ROOT / manifest["archive"]
    if ROOT == Path("/kaggle/working/inventory-agent") and not (ROOT / ".git").exists() and not path.exists():
        # kaggle/build_kernel.py includes the archived results only in its UI mode.
        pytest.skip("Kaggle test bundle intentionally omits the tracked experiment archive")
    assert path.is_dir(), f"Expected the tracked experiment archive at {path}"
    return path


def archive_digest(path):
    data = path.read_bytes()
    if path.suffix in {".csv", ".md"}:
        data = data.replace(b"\r\n", b"\n")  # Git may use CRLF on Windows.
    return hashlib.sha256(data).hexdigest()


def test_published_archive_matches_reviewed_snapshot(archive, manifest):
    """New runs should use a new output directory, not overwrite this snapshot."""
    problems = []
    for name, expected in manifest["files"].items():
        path = archive / name
        if not path.is_file():
            problems.append(f"{name}: missing")
        elif archive_digest(path) != expected:
            problems.append(f"{name}: SHA-256 mismatch")
    assert not problems, (
        f"Archive differs from Git {manifest['reference_git_commit']}:\n" + "\n".join(problems)
    )
