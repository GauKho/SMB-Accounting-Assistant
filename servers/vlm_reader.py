"""Doc anh hoa don bang VLM chay tren may (Qwen2-VL-2B). Nap torch/transformers o lan doc dau tien.

Khong log va khong dua vao loi chuoi model tra ve (co MST, ten, so tien).
"""

from __future__ import annotations

import os
import time

from core.errors import DomainError
from logs import log_event

MIN_PIXELS = 256 * 28 * 28
MAX_PIXELS = 1280 * 28 * 28
MAX_NEW_TOKENS = 600
HINT = "tải model bằng: python -m scripts.download_models; hết VRAM thì đặt RAG_DEVICE=cpu"


def _env() -> None:
    os.environ.setdefault("USE_HUB_KERNELS", "0")  # Windows khong co triton
    os.environ.setdefault("HF_HUB_OFFLINE", "1")  # khong goi mang luc doc


def preload_libraries() -> None:
    """Import torch/transformers (khong nap trong so). Loi o day bo qua: _load se bao VLM_UNAVAILABLE."""
    _env()
    try:
        import torch  # noqa: F401
        from transformers import AutoModelForImageTextToText, AutoProcessor  # noqa: F401
        from transformers.models.qwen2_vl import image_processing_qwen2_vl, modeling_qwen2_vl  # noqa: F401
    except Exception as e:
        log_event("vlm_preload_failed", error=type(e).__name__)


class VlmReader:
    def __init__(self, settings):
        self.model_name, self.device = settings.vlm_model, settings.vlm_device
        self._model = self._proc = None

    def _load(self) -> None:
        _env()
        t0 = time.monotonic()
        try:
            import torch
            from transformers import AutoModelForImageTextToText, AutoProcessor

            if self.device.startswith("cuda") and not torch.cuda.is_available():
                raise RuntimeError("khong co CUDA")
            self._proc = AutoProcessor.from_pretrained(self.model_name, min_pixels=MIN_PIXELS, max_pixels=MAX_PIXELS,
                                                       local_files_only=True)
            self._model = AutoModelForImageTextToText.from_pretrained(
                self.model_name, dtype=torch.bfloat16, device_map=self.device, local_files_only=True)
        except Exception as e:  # khong CUDA, model chua tai, het VRAM
            self._model = self._proc = None
            raise DomainError("VLM_UNAVAILABLE", f"không nạp được model đọc ảnh ({type(e).__name__}); {HINT}") from e
        log_event("vlm_loaded", model=self.model_name, ms=int((time.monotonic() - t0) * 1000))

    def read(self, image, prompt: str) -> str:
        if self._model is None:
            self._load()
        import torch

        t0 = time.monotonic()
        try:
            msgs = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": prompt}]}]
            text = self._proc.apply_chat_template(msgs, add_generation_prompt=True)
            inputs = self._proc(text=[text], images=[image], return_tensors="pt").to(self._model.device)
            with torch.inference_mode():
                out = self._model.generate(**inputs, max_new_tokens=MAX_NEW_TOKENS, do_sample=False)
            answer = self._proc.batch_decode(out[:, inputs["input_ids"].shape[1]:], skip_special_tokens=True)[0]
        except torch.cuda.OutOfMemoryError as e:
            torch.cuda.empty_cache()
            raise DomainError("VLM_UNAVAILABLE", f"hết VRAM khi đọc ảnh; {HINT}") from e
        log_event("vlm_read", ms=int((time.monotonic() - t0) * 1000), chars=len(answer))
        return answer
