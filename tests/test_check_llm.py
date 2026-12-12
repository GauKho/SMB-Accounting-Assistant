import os
import shutil
import subprocess
import sys
from pathlib import Path

def test_check_llm_fails_clearly_when_env_missing(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.pop("OPENAI_BASE_URL", None)
    env.pop("OPENAI_API_KEY", None)
    env.pop("OPENAI_MODEL", None)
    env["PYTHONPATH"] = str(repo) + os.pathsep + env.get("PYTHONPATH", "")
    # Run a copy from temp cwd so load_dotenv() cannot discover the repo .env
    # via the script's location (find_dotenv walks up from caller file path).
    script_copy = tmp_path / "check_llm.py"
    shutil.copy(repo / "scripts" / "check_llm.py", script_copy)
    proc = subprocess.run(
        [sys.executable, str(script_copy)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert proc.returncode != 0
    combined = (proc.stdout + proc.stderr).lower()
    assert "openai_base_url" in combined
    assert "openai_api_key" in combined
    assert "openai_model" in combined
