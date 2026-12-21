"""Make the folder to upload as a Hugging Face Space (public demo, deploy/hf_space).

    .\\.venv\\Scripts\\python -m scripts.build_space [--out dist/hf_space]
    hf auth login
    hf upload <user>/<space> dist/hf_space . --repo-type space

The Space is a Gradio Space on ZeroGPU hardware (the free Gradio option; demo_gradio.py starts api.py itself).
The folder holds the committed code only (git archive HEAD, so .env and other untracked files never go in),
the Space card from deploy/hf_space, the prebuilt RAG index (data/rag, without
backups), the clean fake invoices for the demo ledger, and sample invoices for visitors from
data/video_invoices (make them with: python -m scripts.gen_invoices --n 12 --seed 7 --out data/video_invoices).
"""

from __future__ import annotations

import argparse
import io
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

MARKER = ".space_build"
DEPLOY = Path("deploy/hf_space")
VIDEO = Path("data/video_invoices")
# (file in data/video_invoices, name shown to visitors)
SAMPLES = [
    ("xml/INV-0008.xml", "1_hop_le_duoi_han_muc.xml"),
    ("xml/INV-0002.xml", "2_sai_tong_tien.xml"),
    ("xml/INV-0004.xml", "3_hop_le_vuot_han_muc.xml"),
    ("xml/INV-0009.xml", "4_sai_ma_so_nguoi_mua.xml"),
    ("pdf/INV-0003.pdf", "5_hop_le.pdf"),
    ("pdf/INV-0010.pdf", "6_sai_tien_thue.pdf"),
]


def build(out: Path) -> None:
    if out.exists():
        if not (out / MARKER).exists():
            sys.exit(f"{out} có sẵn và không do script này tạo; chọn --out khác.")
        shutil.rmtree(out)
    missing = [str(VIDEO / src) for src, _ in SAMPLES if not (VIDEO / src).exists()]
    if missing or not Path("data/rag").is_dir():
        sys.exit("Thiếu " + (", ".join(missing) or "data/rag") + ". Xem hướng dẫn đầu file scripts/build_space.py.")

    out.mkdir(parents=True)
    (out / MARKER).write_text("made by scripts.build_space\n", encoding="utf-8")  # first, so a failed build can be redone
    tar = subprocess.run(["git", "archive", "--format=tar", "HEAD"], check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        t.extractall(out)  # our own HEAD; Python 3.11.0 has no filter= yet
    shutil.copy(DEPLOY / "README.md", out / "README.md")  # the Space card replaces the project README
    shutil.copytree("data/rag", out / "data/rag", ignore=shutil.ignore_patterns("*.bak*"))
    synth = out / "data/synth_invoices"
    shutil.copytree("data/synth_invoices/xml", synth / "xml")
    shutil.copy("data/synth_invoices/labels.jsonl", synth / "labels.jsonl")
    (out / "samples").mkdir()
    for src, name in SAMPLES:
        shutil.copy(VIDEO / src, out / "samples" / name)

    files = [p for p in out.rglob("*") if p.is_file()]
    assert not [p for p in files if p.name == ".env" or ".bak" in p.name], "secret or backup in the build"
    size = sum(p.stat().st_size for p in files) / 1e6
    print(f"{out}: {len(files)} file, {size:.0f} MB")
    print(f"Tiếp theo: hf auth login; hf upload <user>/<space> {out.as_posix()} . --repo-type space")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="build_space", description="Tạo thư mục để đưa lên Hugging Face Space.")
    p.add_argument("--out", type=Path, default=Path("dist/hf_space"))
    build(p.parse_args(argv).out)


if __name__ == "__main__":
    main()
