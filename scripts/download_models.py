"""Tai model doc anh hoa don (VLM_MODEL) ve may mot lan; invoice-mcp chi doc ban da tai (offline).

    .\\.venv\\Scripts\\python -m scripts.download_models
"""

from __future__ import annotations

from huggingface_hub import snapshot_download

from config import Settings


def main() -> None:
    model = Settings().vlm_model
    path = snapshot_download(model)
    print(f"Đã tải {model} → {path}")


if __name__ == "__main__":
    main()
