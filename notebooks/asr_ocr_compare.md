# ASR / OCR Compare Runbook (Phase 1)

Phase 1 scaffold for manual benchmark evidence. No datasets/models are bundled or auto-downloaded.
Run these commands only against local data you have prepared.

## Prerequisites

- Activate/use the project venv: `.\.venv\Scripts\python ...`
- Do **not** auto-download datasets or models in scripts.
- Install heavy runtime deps manually when needed (example): `sentence-transformers`/torch for embedding/model work; local ASR runtime for WER measurement.
- Keep source files local (not committed as large/binary artifacts unless intentionally curated).

## 1) ASR WER/CER (`scripts/measure_wer.py`)

### Expected local dataset layout

Prepare a local directory with a manifest and audio files (example):

```text
data/asr/vivos_subset/
  manifest_test.jsonl
  wavs/
    sample_001.wav
    sample_002.wav
```

`manifest_test.jsonl` format (one JSON object per line):

```json
{"audio":"wavs/sample_001.wav","text":"nội dung tham chiếu"}
{"audio":"wavs/sample_002.wav","text":"câu thứ hai"}
```

Accepted manifest names: `manifest_<split>.jsonl`, `<split>.jsonl`, `manifest.jsonl` (or `.tsv`).
Accepted field aliases: `audio`/`audio_path`/`path` and `text`/`transcript`/`reference`/`ref`.

### Command template

```powershell
.\.venv\Scripts\python scripts/measure_wer.py `
  --data-dir data/asr/<dataset_subset> `
  --model D:\models\<local-asr-model> `
  --split test `
  --limit 100 `
  --out eval/results/asr_<dataset>_<split>.jsonl
```

Notes:
- `--data-dir` must exist locally.
- `--model` must be an existing local model path (no auto-download).
- The script computes WER/CER with `jiwer` when reference+hypothesis pairs are available.

### ASR results table (fill manually)

| Dataset | Split | Model (local) | Samples | WER | CER | Notes |
|---|---|---|---:|---:|---:|---|
| VIVOS subset | test | D:\models\... |  |  |  |  |
| FOSD subset | test | D:\models\... |  |  |  |  |

## 2) OCR/VLM compare (`scripts/compare_ocr.py`)

`compare_ocr.py` itself is **pipeline-agnostic**. It does **not** bundle PaddleOCR, VietOCR, PaddleOCR/VietOCR, a VLM, OCR/LLM model code, adapter executables, model checkpoints, or datasets; no model or dataset is auto-downloaded. Provide an external local adapter command template or JSON config. External model/dataset/adapter paths must already exist; missing pieces should fail clearly. Keep credentials for any separately configured OpenAI-compatible endpoint out of this runbook and repository.

### Adapter contract

- Command template placeholders: `{image}`, `{pipeline}`, `{images_dir}`.
- The adapter reads one image and prints the final output to stdout as **UTF-8**.
- Adapter must exit `0`, launch successfully, render its command, and print non-empty stdout on success.
- On per-image launch/rendering failure, adapter non-zero exit, empty output, or other per-image adapter error, `extracted=""`, `error` contains the reason, and processing continues; on success `error=null` and `extracted` contains the final printed output.
- Output JSONL (including required `image`, `pipeline`, `extracted`, `error`) is UTF-8. The legacy `text` field, when present, mirrors `extracted` on success.
- Prefer JSON `argv` over a shell command template when paths contain spaces; `{image}` can then be its own argument without shell quoting.

### Pipeline A adapter

Pipeline A is **OCR extraction + LLM JSON structuring**, not an OCR-only adapter:

1. An external OCR component such as PaddleOCR/VietOCR (or another locally installed OCR engine) extracts text from the image.
2. The adapter sends that OCR text to a configured **OpenAI-compatible** endpoint for **LLM JSON structuring**, using any external prompt/schema/model configuration required by that adapter.
3. The adapter prints the final structured output it wants recorded, as UTF-8, to stdout. On success `extracted` contains that final printed output; on per-image failure `extracted=""`, `error` is set.

No PaddleOCR, VietOCR, or LLM JSON structuring components are added or downloaded by `compare_ocr.py`. OCR checkpoints, LLM model/dataset paths, adapter scripts, and endpoint settings are external; external model/dataset paths fail clearly when missing. `--pipeline A` supplies only the pipeline label.

### Pipeline B adapter

Pipeline B uses an **external VLM adapter**. The adapter passes the image (or an image reference) to a separately installed/configured VLM, applies any external prompting or output shaping, and prints the VLM's final output as UTF-8 to stdout. On success `extracted` contains that final printed output; on per-image failure `extracted=""`, `error` is set. No VLM package or model is bundled or auto-downloaded; external model/dataset/adapter paths fail clearly. `--pipeline B` supplies only the pipeline label.

### PowerShell example: JSON `argv`

Example JSON `argv` config (`eval/ocr_adapter_a.json`); note `\\` inside JSON strings on Windows and `{image}` as a separate argument:

```json
{
  "argv": [
    "python",
    "path\\to\\my_ocr_adapter.py",
    "--image",
    "{image}",
    "--pipeline",
    "{pipeline}",
    "--images-dir",
    "{images_dir}"
  ]
}
```

Run in PowerShell:

```powershell
.\.venv\Scripts\python scripts/compare_ocr.py `
  --images-dir data/ocr/mc_ocr_subset/images `
  --pipeline A `
  --adapter eval/ocr_adapter_a.json `
  --limit 50 `
  --out eval/results/ocr_pipeline_a.jsonl
```

Repeat for pipeline B on the same image set with `--pipeline B`, a Pipeline B adapter config, and an output path such as `eval/results/ocr_pipeline_b.jsonl`; compare outputs.

### OCR comparison table (fill manually)

| Image set | Pipeline | Adapter (local) | Images | OK | Errors | Exact/usable rate | Notes |
|---|---|---|---:|---:|---:|---:|---|
| MC-OCR subset | A | ... |  |  |  |  |  |
| MC-OCR subset | B | ... |  |  |  |  |  |

### Per-sample review template

| Image | Pipeline A text (short) | Pipeline B text (short) | Preferred | Reason |
|---|---|---|---|---|
| sample_001.jpg |  |  | A/B/tie |  |
| sample_002.jpg |  |  | A/B/tie |  |

## 3) RAG question check (`scripts/check_rag.py`)

After local regulation corpus is ingested/indexed, run:

```powershell
.\.venv\Scripts\python scripts/check_rag.py `
  --questions eval/regulation_questions.phase1.jsonl `
  --mode direct `
  --out eval/results/rag_phase1_check.jsonl
```

Manual review: inspect top-5 results for relevance on the 20-question set (including out-of-scope questions).

## Evidence to capture

- Command used (full args)
- Dataset/model/adapter local paths
- Output JSONL path
- Summary metrics (WER/CER or OCR OK/error counts)
- Manual relevance/quality notes

## 3) Kết quả Phase 2b: chọn VLM đọc ảnh hóa đơn (15/12/2026)

10 hóa đơn giả (`scripts.gen_invoices --seed 7`) chụp giả lập (render 150 dpi, xoay ±2°, làm mờ, JPEG q70), RTX 4050 Laptop 6 GB.

| Model | Cách chạy | s/ảnh | VRAM | MST | Ký hiệu | Số | Ngày | Trước thuế | Thuế | Tổng |
|---|---|---|---|---|---|---|---|---|---|---|
| Qwen2-VL-2B (spike, prompt đầu) | bf16 GPU | 12.7 | 4.8 GB | 10 | 10 | 10 | 3 | 9 | 10 | 9 |
| Qwen2.5-VL-3B | 4-bit GPU | 16 | 3 GB | kém hơn 2B | | | | | | |
| Qwen2.5-VL-3B | bf16 + CPU offload | ~68 | | đúng nhưng quá chậm | | | | | | |
| **Qwen2-VL-2B (đã chọn, prompt + parser cuối)** | bf16 GPU | **16.0** | 4.8 GB | **10** | **9** | **10** | **10** | **10** | **10** | **10** |

Chạy lại: `$env:RUN_VLM_IT=1; .\.venv\Scripts\python -m pytest tests/test_vlm_it.py -s`.
Ký hiệu sai mẫu (ví dụ chép nhầm tiêu đề "VAT INVOICE") được để trống cho người duyệt điền; ảnh luôn qua người duyệt.

## 4) Đo lại trên 200 ảnh, thử prompt và độ phân giải (22/12/2026)

200 ảnh chụp giả lập từ PDF của `data/synth_invoices` (`python -m scripts.measure_vlm_photos --read`; chữ thô của model lưu ở `eval/results/`, chấm lại không cần GPU). Tên so không phân biệt hoa thường, dấu phải đúng. Số đếm là trường đúng.

| Cấu hình | Tên bán | MST bán | MST mua | Ký hiệu | Trước thuế | Thuế | Tổng | s/ảnh |
|---|---|---|---|---|---|---|---|---|
| **Prompt hiện tại, `MAX_PIXELS` 1280·28² (đang dùng)** | 73 | 96 (102 để trống) | 169 | 171 | **189** | **199** | **199** | ~20 |
| `MAX_PIXELS` 2048·28² | 95 | 136 (60 để trống) | 184 | 174 | 154 | 187 | 190 | ~20–25 |
| Hai lần đọc (đầu hóa đơn ở 2048, tiền ở 1280; mô phỏng từ hai lần trên) | 95 | 137 | 185 | 175 | 189 | 199 | 199 | ~40–45 |

Thử trên 40 ảnh đầu rồi bỏ: prompt mô tả từng ô tên (tên bán 13 → 11), prompt mô tả hai khối người bán/mua (tên mua vẫn 0, ký hiệu 31 → 28), prompt chỉ dòng chứa từng số tiền ở độ phân giải 2048 (trước thuế 32 → 27). Sửa prompt không giúp đọc tên: lỗi chủ yếu là sai dấu ("Mẫu" → "Mậu", "Tâm" → "Tần"). Độ phân giải cao đọc tên và MST tốt hơn nhưng hay lấy số của một dòng hàng làm tiền trước thuế; 43/46 lỗi tiền bị `TOTAL_MATCH` bắt, 3 lọt. Giữ cấu hình đang dùng; tên người mua gần như luôn sai (4/200 ở mọi cấu hình), ảnh nào cũng qua người duyệt.
