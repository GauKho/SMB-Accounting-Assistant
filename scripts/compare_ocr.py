"""Compare OCR/VLM pipelines on a local image directory (Phase 1 scaffold).

No bundled OCR/VLM. The adapter is a user-provided command template or JSON config.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}


def _fail(message: str, exit_code: int = 1) -> "None":
    _echo(f"ERROR: {message}", err=True)
    raise SystemExit(exit_code)


def _load_adapter(adapter: str) -> dict[str, Any]:
    """Load adapter definition.

    Supported forms:
    - Inline command template string (default): uses {image} / {pipeline} / {images_dir}
    - JSON config file path with {"command": "..."} or {"argv": ["...", "{image}", ...]}
    """
    adapter_path = Path(adapter)
    if adapter_path.suffix.lower() == ".json" and not adapter_path.exists():
        _fail(f"adapter config path is missing: {adapter_path}")
    if adapter_path.exists() and adapter_path.is_file() and adapter_path.suffix.lower() == ".json":
        try:
            config = json.loads(adapter_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            _fail(f"adapter config is not valid JSON: {adapter_path} ({exc})")
        if not isinstance(config, dict):
            _fail(f"adapter config must be a JSON object: {adapter_path}")
        if "command" in config:
            if not isinstance(config["command"], str) or not config["command"].strip():
                _fail(f"adapter config 'command' must be a non-empty string: {adapter_path}")
            return {"kind": "command", "command": config["command"], "source": str(adapter_path)}
        if "argv" in config:
            argv = config["argv"]
            if not isinstance(argv, list) or not argv or not all(isinstance(x, str) for x in argv):
                _fail(f"adapter config 'argv' must be a non-empty string list: {adapter_path}")
            return {"kind": "argv", "argv": argv, "source": str(adapter_path)}
        _fail(
            f"adapter config must contain 'command' (template string) or 'argv' (string list): {adapter_path}"
        )

    # Inline template string.
    if not adapter.strip():
        _fail("adapter command template is empty")
    return {"kind": "command", "command": adapter, "source": "inline"}


def _echo(message: Any = "", *, err: bool = False) -> None:
    """Print without letting a legacy console encoding break result output."""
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
        # Last-resort ASCII rendering for restrictive/custom console streams.
        print(text.encode("ascii", errors="backslashreplace").decode("ascii"), file=stream)


def _render_command(adapter: dict[str, Any], *, image: Path, pipeline: str, images_dir: Path) -> dict[str, Any]:
    values = {
        "image": str(image),
        "pipeline": pipeline,
        "images_dir": str(images_dir),
    }
    if adapter["kind"] == "argv":
        argv = [part.format(**values) for part in adapter["argv"]]
        return {"argv": argv, "shell": False, "display": subprocess.list2cmdline(argv)}
    command = adapter["command"].format(**values)
    return {"argv": command, "shell": True, "display": command}


def _iter_images(images_dir: Path) -> list[Path]:
    images = [
        p for p in sorted(images_dir.iterdir())
        if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
    ]
    return images


def _safe_exception_message(exc: Exception) -> str:
    """Render an exception for a per-image error without letting __str__ escape."""
    try:
        message = str(exc).strip()
    except Exception:
        message = ""
    if message:
        return message
    try:
        return exc.__class__.__name__ or "UnknownError"
    except Exception:  # pragma: no cover - extraordinary exception proxy
        return "UnknownError"


def _run_adapter(adapter: dict[str, Any], *, image: Path, pipeline: str, images_dir: Path) -> dict[str, Any]:
    # Best-effort command display for render/launch failures; successful runs use
    # the exact rendered command returned by _render_command. Constructing this
    # display itself must not defeat per-image error containment.
    if adapter.get("kind") == "argv":
        argv = adapter.get("argv", [])
        if isinstance(argv, list) and all(isinstance(part, str) for part in argv):
            try:
                best_effort_command = subprocess.list2cmdline(argv)
            except Exception:
                best_effort_command = ""
        else:
            best_effort_command = ""
    else:
        best_effort_command = str(adapter.get("command", ""))

    record: dict[str, Any] = {
        "image": str(image),
        "pipeline": pipeline,
        "command": best_effort_command,
        "returncode": None,
        "stdout": "",
        "stderr": "",
        # Spec output fields (`extracted`, `error`); `text` kept as a convenience alias.
        "extracted": "",
        "text": "",
        "error": None,
        "status": "error",
    }

    try:
        rendered = _render_command(adapter, image=image, pipeline=pipeline, images_dir=images_dir)
        record["command"] = rendered["display"]
        proc = subprocess.run(
            rendered["argv"],
            shell=rendered["shell"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        record["returncode"] = proc.returncode

        # Real subprocess.run(text=True) returns strings. Treat malformed output
        # as a per-image adapter error instead of losing this/other images.
        stdout = proc.stdout
        stderr = proc.stderr
        if not isinstance(stdout, str) or not isinstance(stderr, str):
            raise ValueError("adapter subprocess output must be text (stdout/stderr); expected OCR text on stdout")
        record["stdout"] = stdout
        record["stderr"] = stderr

        if proc.returncode != 0:
            record["status"] = "error"
            record["extracted"] = ""
            record["text"] = ""
            record["error"] = (stderr or stdout).strip() or f"adapter exited with code {proc.returncode}"
            return record

        text = stdout.strip()
        if not text:
            record["status"] = "error"
            record["extracted"] = ""
            record["text"] = ""
            record["error"] = "adapter produced empty stdout; expected OCR text on stdout"
            return record

        record["status"] = "ok"
        record["text"] = text
        record["extracted"] = text
        record["error"] = None
        return record
    except Exception as exc:
        # Any rendering, launch, output-processing, or adapter-processing failure
        # is a per-image result, not a reason to discard other images.
        record["status"] = "error"
        record["extracted"] = ""
        record["text"] = ""
        record["error"] = _safe_exception_message(exc)
        if not isinstance(record.get("stdout"), str):
            record["stdout"] = ""
        if not isinstance(record.get("stderr"), str):
            record["stderr"] = ""
        return record


def run(args: argparse.Namespace) -> int:
    images_dir = Path(args.images_dir)
    if not images_dir.exists():
        _fail(f"images directory is missing: {images_dir}")
    if not images_dir.is_dir():
        _fail(f"images path is not a directory: {images_dir}")

    if not args.adapter:
        _fail("--adapter is required (command template or JSON config path). No bundled OCR/VLM is provided.")

    adapter = _load_adapter(args.adapter)

    # Require inline command templates to reference the input. JSON-configured
    # `command` and `argv` adapters may intentionally run without `{image}`.
    if adapter["kind"] == "command" and adapter.get("source") == "inline":
        template = adapter["command"]
        if "{image}" not in template:
            _fail("adapter command template must include {image} placeholder")

    images = _iter_images(images_dir)
    if not images:
        _fail(
            f"no supported images found in {images_dir} "
            f"(supported: {', '.join(sorted(IMAGE_EXTENSIONS))})"
        )

    if args.limit is not None:
        if args.limit < 0:
            _fail("--limit must be >= 0")
        images = images[: args.limit]
    if not images:
        _fail("no images to process after applying --limit filter")

    results: list[dict[str, Any]] = []
    for image in images:
        record = _run_adapter(adapter, image=image, pipeline=args.pipeline, images_dir=images_dir)
        results.append(record)
        status = record["status"]
        if status == "ok":
            preview = record["text"].replace("\n", " ")[:80]
            _echo(f"[ok] {image.name}: {preview}")
        else:
            _echo(f"[error] {image.name}: {record.get('error', '')}", err=True)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with out_path.open("w", encoding="utf-8") as fh:
            for item in results:
                fh.write(json.dumps(item, ensure_ascii=False) + "\n")
        _echo(f"Wrote results: {out_path}")

    ok_count = sum(1 for r in results if r["status"] == "ok")
    error_count = len(results) - ok_count
    summary = {
        "images_dir": str(images_dir),
        "pipeline": args.pipeline,
        "adapter": args.adapter,
        "total": len(results),
        "ok": ok_count,
        "errors": error_count,
    }
    _echo(json.dumps(summary, ensure_ascii=False))

    # Non-zero exit when every image failed (clear failure signal for automation).
    return 0 if ok_count > 0 else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run an OCR/VLM adapter over local images and emit JSONL results. "
            "No bundled OCR/VLM; provide an adapter command template or JSON config."
        )
    )
    parser.add_argument(
        "--images-dir",
        required=True,
        help="Local directory containing images to process.",
    )
    parser.add_argument(
        "--pipeline",
        required=True,
        choices=["A", "B"],
        help="Pipeline label to record (A or B).",
    )
    parser.add_argument(
        "--adapter",
        required=True,
        help=(
            "Adapter command template or JSON config path. "
            "Template placeholders: {image}, {pipeline}, {images_dir}. "
            "Example: use JSON config with 'argv' for image paths containing spaces. "
            "JSON config may contain 'command' (template string) or 'argv' (string list)."
        ),
    )
    parser.add_argument(
        "--out",
        default=None,
        help="Optional JSONL output path (one record per image).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional max number of images to process.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
