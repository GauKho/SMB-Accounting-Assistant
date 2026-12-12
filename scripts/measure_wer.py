"""Measure ASR WER/CER on a local dataset (Phase 1 scaffold).

No automatic dataset or model download. All inputs must exist locally.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def _fail(message: str, exit_code: int = 1) -> "None":
    _echo(f"ERROR: {message}", err=True)
    raise SystemExit(exit_code)


def _echo(message: Any = "", *, err: bool = False) -> None:
    """Print safely on legacy/restrictive console encodings."""
    stream = sys.stderr if err else sys.stdout
    text = str(message)
    encoding = getattr(stream, "encoding", None) or "utf-8"
    try:
        safe = text.encode(encoding, errors="replace").decode(encoding, errors="replace")
    except (LookupError, UnicodeError):
        safe = text.encode("ascii", errors="replace").decode("ascii")
    try:
        print(safe, file=stream)
    except UnicodeEncodeError:
        print(text.encode("ascii", errors="backslashreplace").decode("ascii"), file=stream)


def _resolve_audio_path(raw: str, *, manifest_path: Path, data_dir: Path) -> Path:
    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate
    manifest_relative = (manifest_path.parent / candidate).resolve()
    if manifest_relative.exists():
        return manifest_relative
    return (data_dir / candidate).resolve()


def _load_manifest(data_dir: Path, split: str) -> list[dict[str, Any]]:
    candidates = [
        data_dir / f"manifest_{split}.jsonl",
        data_dir / f"{split}.jsonl",
        data_dir / "manifest.jsonl",
        data_dir / f"manifest_{split}.tsv",
        data_dir / f"{split}.tsv",
        data_dir / "manifest.tsv",
    ]
    manifest_path = next((p for p in candidates if p.exists()), None)
    if manifest_path is None:
        tried = ", ".join(p.name for p in candidates)
        _fail(
            "no manifest found in dataset directory "
            f"{data_dir} (tried: {tried}). "
            "Provide a local manifest with audio path and reference text."
        )

    rows: list[dict[str, Any]] = []
    if manifest_path.suffix.lower() == ".jsonl":
        for line_no, line in enumerate(
            manifest_path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                _fail(f"invalid JSON in {manifest_path} line {line_no}: {exc}")
            if not isinstance(row, dict):
                _fail(f"manifest row must be an object at {manifest_path} line {line_no}")
            rows.append(row)
    else:
        # TSV: audio_path<TAB>text (or headered)
        lines = [ln for ln in manifest_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if not lines:
            _fail(f"manifest is empty: {manifest_path}")
        header = [h.strip().lower() for h in lines[0].split("\t")]
        has_header = any(h in {"audio", "audio_path", "path", "text", "transcript", "reference", "ref"} for h in header)
        data_lines = lines[1:] if has_header else lines
        if has_header:
            for line_no, line in enumerate(data_lines, start=2):
                parts = line.split("\t")
                row = {header[i]: parts[i] if i < len(parts) else "" for i in range(len(header))}
                rows.append(row)
        else:
            for line_no, line in enumerate(data_lines, start=1):
                parts = line.split("\t")
                if len(parts) < 2:
                    _fail(f"TSV manifest row needs at least 2 columns at {manifest_path} line {line_no}")
                rows.append({"audio": parts[0], "text": parts[1]})

    if not rows:
        _fail(f"manifest is empty: {manifest_path}")

    # Normalize required fields.
    normalized: list[dict[str, Any]] = []
    for idx, row in enumerate(rows, start=1):
        audio = row.get("audio") or row.get("audio_path") or row.get("path")
        reference = row.get("text") or row.get("transcript") or row.get("reference") or row.get("ref")
        if not audio or reference is None:
            _fail(
                "manifest row missing audio/reference fields "
                f"(row {idx} in {manifest_path}); expected audio/audio_path/path and text/transcript/reference/ref"
            )
        audio_path = _resolve_audio_path(str(audio), manifest_path=manifest_path, data_dir=data_dir)
        normalized.append(
            {
                "audio_path": str(audio_path),
                "reference": str(reference),
                "row_index": idx,
                "manifest": str(manifest_path),
            }
        )
    return normalized


def _load_transcriber(model: str):
    """Load an ASR transcriber from a local model path. No auto-download."""
    model_path = Path(model)
    if not model_path.exists():
        _fail(
            "model path is missing or not local: "
            f"{model}. Provide an existing local model directory/path (automatic download is disabled)."
        )

    # Prefer faster-whisper when available; fall back to openai-whisper.
    try:
        from faster_whisper import WhisperModel  # type: ignore

        try:
            model_obj = WhisperModel(str(model_path), local_files_only=True)
        except TypeError:
            # Older/newer versions may not accept local_files_only; local path still avoids download.
            model_obj = WhisperModel(str(model_path))

        def transcribe(audio_path: str) -> str:
            segments, _info = model_obj.transcribe(audio_path)
            return " ".join(seg.text.strip() for seg in segments if getattr(seg, "text", "").strip()).strip()

        return transcribe
    except ModuleNotFoundError:
        pass

    try:
        import whisper  # type: ignore

        model_obj = whisper.load_model(str(model_path))

        def transcribe(audio_path: str) -> str:
            result = model_obj.transcribe(audio_path)
            text = result.get("text", "") if isinstance(result, dict) else ""
            return str(text).strip()

        return transcribe
    except ModuleNotFoundError:
        pass

    _fail(
        "no supported ASR runtime is installed (tried faster-whisper, whisper). "
        "Install a local ASR runtime manually; this script does not auto-download models."
    )


def _compute_metrics(references: list[str], hypotheses: list[str]) -> dict[str, float]:
    try:
        from jiwer import cer, wer
    except ModuleNotFoundError as exc:
        _fail(f"jiwer is required to compute WER/CER but is not installed: {exc}")
    return {
        "wer": float(wer(references, hypotheses)),
        "cer": float(cer(references, hypotheses)),
    }


def run(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    if not data_dir.exists():
        _fail(f"dataset path is missing: {data_dir}")

    rows = _load_manifest(data_dir, args.split)
    if args.limit is not None:
        if args.limit < 0:
            _fail("--limit must be >= 0")
        rows = rows[: args.limit]
    if not rows:
        _fail("no samples to evaluate after applying --split/--limit filters")

    if not args.model:
        _fail("--model is required (local model path). Automatic model download is disabled.")

    transcribe = _load_transcriber(args.model)

    results: list[dict[str, Any]] = []
    references: list[str] = []
    hypotheses: list[str] = []
    for row in rows:
        audio_path = Path(row["audio_path"])
        if not audio_path.exists():
            _fail(f"audio file is missing: {audio_path}")
        hypothesis = transcribe(str(audio_path))
        reference = row["reference"]
        references.append(reference)
        hypotheses.append(hypothesis)
        per = _compute_metrics([reference], [hypothesis])
        results.append(
            {
                "audio_path": str(audio_path),
                "reference": reference,
                "hypothesis": hypothesis,
                "wer": per["wer"],
                "cer": per["cer"],
            }
        )

    metrics = _compute_metrics(references, hypotheses)
    summary = {
        "data_dir": str(data_dir),
        "split": args.split,
        "model": args.model,
        "samples": len(results),
        "wer": metrics["wer"],
        "cer": metrics["cer"],
    }

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8") as fh:
            for item in results:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")
            fh.write(json.dumps({"summary": summary}, ensure_ascii=False) + "\n")
        _echo(f"Wrote results: {out_path}")

    _echo(json.dumps(summary, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Measure WER/CER on a local ASR dataset. No automatic dataset/model download."
    )
    parser.add_argument(
        "--data-dir",
        required=True,
        help="Local dataset directory containing a manifest and audio files.",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Local ASR model path (must exist). No automatic download.",
    )
    parser.add_argument(
        "--split",
        default="test",
        help="Dataset split name used to locate manifest_<split>.jsonl (default: test).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional max number of samples to evaluate.",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Optional JSONL output path for per-sample results and summary.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
