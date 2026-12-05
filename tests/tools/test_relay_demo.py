"""The playtest demo must work with one command, from any folder, with no relay already running."""
import subprocess
import sys
from pathlib import Path

DEMO = Path(__file__).resolve().parents[2] / "tools" / "relay_demo.py"


def test_demo_starts_its_own_relay_from_another_folder(tmp_path):
    result = subprocess.run([sys.executable, str(DEMO)], cwd=tmp_path, capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Demo finished." in result.stdout


def test_demo_explains_unreachable_relay(tmp_path):
    result = subprocess.run([sys.executable, str(DEMO), "http://127.0.0.1:9"], cwd=tmp_path,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 1
    assert "Couldn't reach the relay" in result.stdout
    assert "Traceback" not in result.stderr
