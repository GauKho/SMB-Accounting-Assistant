"""Gradio page for the public demo on Hugging Face Spaces (deploy/hf_space); same features as demo_ui.py.

    .\\.venv\\Scripts\\python api.py --demo
    .\\.venv\\Scripts\\python demo_gradio.py           # http://127.0.0.1:7860, API_URL default http://127.0.0.1:8000

On a Space (SPACE_ID is set) it also fills the demo ledger, downloads the retrieval models and starts api.py itself.
DEMO_ACCESS_CODE asks for a code first, SAMPLES_DIR offers sample invoices, ACCEPT_IMAGES=0 hides photo upload.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import requests

from core.schemas import FIELD_LABELS
from demo_ui import DEFAULT_FILE_TEXT, LABELS, MONEY_COLUMNS, TIMEOUT_S, _shown, changed_fields, code_ok, fmt_vnd, meta_line

FIELD_KEYS = {label: key for key, label in FIELD_LABELS.items()}  # edited grid rows come back by label

try:  # ZeroGPU refuses to start a Space without one GPU function; the models here run on CPU
    import spaces

    @spaces.GPU
    def _zero_gpu_placeholder() -> None:
        return None
except ImportError:
    pass

API_URL = os.environ.get("API_URL", "http://127.0.0.1:8000")
SPACE_DEFAULTS = {"SHOP_TAX_ID": "9900000001", "DEMO_MAX_TURNS_PER_DAY": "150", "RAG_DEVICE": "cpu",
                  "ACCEPT_IMAGES": "0", "SAMPLES_DIR": "samples"}
NOT_IN = "Chưa nhập mã truy cập."
REVIEW_OPEN = "⚠ Đang chờ duyệt hóa đơn: bấm Duyệt, Lưu bản sửa, Từ chối hoặc Bỏ lượt trước khi gửi câu mới."


def api_call(method: str, path: str, **kw) -> tuple[dict | None, str | None]:
    try:
        resp = requests.request(method, API_URL + path, timeout=TIMEOUT_S, **kw)
    except requests.ConnectionError:
        return None, "Backend chưa sẵn sàng, thử lại sau ít phút."
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail")
        except ValueError:
            detail = resp.text
        return None, detail if isinstance(detail, str) else str(detail)
    return resp.json(), None


class Demo:
    """Event handlers; state is per browser session: {"authed", "pending", "thread_id"}."""

    def __init__(self, call=api_call, access_code: str = ""):
        self.call, self.access_code = call, access_code

    def new_state(self) -> dict:
        return {"authed": not self.access_code, "pending": None, "thread_id": None}

    def login(self, code: str, state: dict) -> tuple[dict, str]:
        if code_ok(code or "", self.access_code):
            return {**state, "authed": True}, ""
        return state, "Mã truy cập không đúng."

    def _take(self, r: dict | None, err: str | None, history: list, state: dict) -> None:
        if r is None:
            history.append({"role": "assistant", "content": "⚠ " + (err or "Lỗi không rõ.")})
            return
        state["pending"], state["thread_id"] = r["pending"], r["thread_id"] if r["pending"] else None
        text = r["pending"]["question"] if r["pending"] and r["pending"]["type"] == "clarify" else r["reply"]
        if text:
            history.append({"role": "assistant", "content": f"{text}\n\n*{meta_line(r)}*"})

    def send(self, text: str, upload: str | None, history: list, state: dict) -> tuple[list, dict]:
        history, state = list(history or []), dict(state)
        if not state["authed"]:
            return history + [{"role": "assistant", "content": NOT_IN}], state
        text = (text or "").strip()
        p = state["pending"]
        if p and p["type"] == "clarify":
            if not text:
                return history, state
            history.append({"role": "user", "content": text})
            r, err = self.call("POST", "/resume", json={"thread_id": state["thread_id"], "answer": {"text": text}})
        elif p:  # a review is open: answer it with its buttons
            return history + [{"role": "assistant", "content": REVIEW_OPEN}], state
        else:
            if not text and not upload:
                return history, state
            text = text or DEFAULT_FILE_TEXT
            name = Path(upload).name if upload else ""
            history.append({"role": "user", "content": text + (f"\n\n📎 {name}" if upload else "")})
            files = {"file": (name, Path(upload).read_bytes())} if upload else None
            r, err = self.call("POST", "/turn", data={"text": text}, files=files)
        self._take(r, err, history, state)
        return history, state

    def review_view(self, state: dict) -> dict:
        """What the review box shows: hidden unless a review is pending."""
        p = state.get("pending")
        if not state.get("authed") or not p or p["type"] != "review":
            return {"visible": False}
        proposal = p["proposal"]
        reasons = p.get("reasons_text") or "**Cần duyệt trước khi ghi sổ:** " + (", ".join(p["reasons"]) or "-")
        if "patch" in proposal:  # edit of an existing entry: before/after only
            return {"visible": True, "reasons": f"{reasons}\n\nTrước: `{proposal['before']}`\n\nSửa thành: "
                    f"`{proposal['patch']}`", "rows": [], "categories": [], "category": None, "allowed": p["allowed"]}
        current = (p.get("category") or {}).get("name")
        cats = (self.call("GET", "/categories")[0] or {}).get("categories") or ([current] if current else [])
        return {"visible": True, "reasons": reasons, "rows": [[FIELD_LABELS.get(k, k), _shown(v)] for k, v in proposal.items()],
                "categories": cats, "category": current if current in cats else (cats[0] if cats else None),
                "allowed": p["allowed"]}

    def act(self, action: str, rows: list, category: str | None, history: list, state: dict) -> tuple[list, dict]:
        history, state = list(history or []), dict(state)
        p = state.get("pending")
        if not state["authed"] or not p or (p["type"] != "review" and action != "skip"):
            return history, state
        if action == "skip":
            state["pending"] = state["thread_id"] = None
            return history, state
        answer = {"action": action}
        if action == "edit":
            form = {FIELD_KEYS.get(str(r[0]), str(r[0])): "" if r[1] is None else str(r[1]) for r in rows or [] if r and r[0]}
            fields = changed_fields(p["proposal"], form, (p.get("category") or {}).get("name"), category or "")
            if not fields:
                history.append({"role": "assistant", "content": "⚠ Chưa sửa trường nào."})
                return history, state
            answer["fields"] = fields
        history.append({"role": "user", "content": LABELS[action] + (f": {answer['fields']}" if action == "edit" else "")})
        r, err = self.call("POST", "/resume", json={"thread_id": state["thread_id"], "answer": answer})
        self._take(r, err, history, state)
        return history, state

    def title(self) -> str:
        health, err = self.call("GET", "/health")
        if health is None:
            return f"# Trợ lý kế toán\n\n⚠ Chưa kết nối được api.py ở {API_URL} ({err}); chạy api.py rồi tải lại trang."
        return "# Trợ lý kế toán" + (" · sổ demo" if health.get("demo") else "")

    def ledger(self, state: dict) -> tuple[list, str]:
        if not state.get("authed"):
            return [], NOT_IN
        data, err = self.call("GET", "/entries", params={"limit": 50})
        if data is None:
            return [], "⚠ " + (err or "")
        rows = [{**e, **{c: fmt_vnd(e.get(c)) for c in MONEY_COLUMNS}} for e in data["entries"]]
        return rows, f"Tổng {data['total']} bút toán, hiện {len(rows)} mới nhất."


def build(demo: Demo, samples: list[str], upload_types: list[str]):
    import gradio as gr
    import pandas as pd

    def review_updates(state):
        v = demo.review_view(state)
        allowed = v.get("allowed", [])
        return (gr.update(visible=v["visible"]), v.get("reasons", ""),
                gr.update(value=v.get("rows", []), visible=bool(v.get("rows"))),
                gr.update(choices=v.get("categories", []), value=v.get("category"), visible=bool(v.get("categories"))),
                *[gr.update(visible=a in allowed) for a in LABELS], gr.update(visible=bool(state.get("pending"))))

    with gr.Blocks(title="Trợ lý kế toán") as ui:
        state = gr.State(demo.new_state)
        title = gr.Markdown("# Trợ lý kế toán")
        with gr.Column(visible=bool(demo.access_code)) as gate:
            code = gr.Textbox(label="Mã truy cập", type="password")
            enter, gate_msg = gr.Button("Vào", variant="primary"), gr.Markdown()
        with gr.Column(visible=not demo.access_code) as main:
            with gr.Tab("Chat"):
                chat = gr.Chatbot(height=480, label="Hội thoại")
                with gr.Group(visible=False) as review:
                    reasons = gr.Markdown()
                    rows = gr.Dataframe(headers=["trường", "giá trị"], type="array", interactive=True,
                                        label="Sửa trường rồi bấm Lưu bản sửa (tiền viết 33.000.000)")
                    category = gr.Dropdown(label="danh mục")
                    with gr.Row():
                        buttons = {a: gr.Button(label, variant="primary" if a == "approve" else "secondary")
                                   for a, label in LABELS.items()}
                skip = gr.Button("Bỏ lượt", visible=False, size="sm")  # review or clarify question pending
                if samples:
                    with gr.Accordion("Hóa đơn mẫu (dữ liệu giả, mọi người dùng chung một sổ demo): tải về rồi "
                                      "kéo vào ô bên dưới", open=False):
                        with gr.Row():
                            for path in samples:
                                gr.DownloadButton(Path(path).name, value=path, size="sm")
                upload = gr.File(label=f"Hóa đơn ({', '.join(upload_types)})", file_types=[f".{t}" for t in upload_types])
                with gr.Row():
                    text = gr.Textbox(placeholder="Gõ câu hỏi hoặc lệnh, Enter để gửi", show_label=False, scale=5)
                    send = gr.Button("Gửi", variant="primary", scale=1)
            with gr.Tab("Sổ") as ledger_tab:
                refresh, ledger_note = gr.Button("Làm mới"), gr.Markdown()
                ledger = gr.Dataframe(interactive=False)

        review_outputs = [review, reasons, rows, category, *buttons.values(), skip]
        enter.click(demo.login, [code, state], [state, gate_msg]).then(
            lambda s: (gr.update(visible=not s["authed"]), gr.update(visible=s["authed"])), state, [gate, main])

        def on_send(t, f, h, s):
            h, s = demo.send(t, f, h, s)
            return h, s, "", None, *review_updates(s)

        for ev in (text.submit, send.click):
            ev(on_send, [text, upload, chat, state], [chat, state, text, upload, *review_outputs])
        for action, button in {**buttons, "skip": skip}.items():
            button.click(lambda r, c, h, s, a=action: demo.act(a, r, c, h, s), [rows, category, chat, state],
                         [chat, state]).then(review_updates, state, review_outputs)
        def on_refresh(s):
            rows, note = demo.ledger(s)
            return pd.DataFrame(rows), note  # the grid shows a list of dicts as [object Object]

        for ev in (refresh.click, ledger_tab.select):  # like demo_ui, the ledger loads without a click
            ev(on_refresh, state, [ledger, ledger_note])
        ui.load(demo.title, None, title)
    return ui


def start_backend() -> None:
    """On the Space: fresh demo ledger, models in the cache, api.py on 127.0.0.1:8000; wait until it answers."""
    from huggingface_hub import snapshot_download

    for k, v in SPACE_DEFAULTS.items():
        os.environ.setdefault(k, v)
    subprocess.run([sys.executable, "-m", "scripts.seed_ledger"], check=True)
    snapshot_download("BAAI/bge-m3", ignore_patterns=["onnx/*", "imgs/*"])
    snapshot_download("BAAI/bge-reranker-v2-m3")
    subprocess.Popen([sys.executable, "api.py", "--demo"])
    for _ in range(300):
        if api_call("GET", "/health")[0]:
            return
        time.sleep(2)


def main() -> None:
    if os.environ.get("SPACE_ID"):
        start_backend()
    folder = os.environ.get("SAMPLES_DIR", "")
    samples = sorted(str(p) for p in Path(folder).iterdir()) if folder else []
    types = ["xml", "pdf"] + (["jpg", "jpeg", "png"] if os.environ.get("ACCEPT_IMAGES", "1") == "1" else [])
    build(Demo(access_code=os.environ.get("DEMO_ACCESS_CODE", "")), samples, types).launch(
        allowed_paths=[folder] if folder else None,
        run_history=False, footer_links=["gradio"],
        max_file_size="10mb")  # same as MAX_FILE_MB and Streamlit's maxUploadSize  # run history would keep the access code in the browser


if __name__ == "__main__":
    main()
