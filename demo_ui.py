"""Web page for the accounting assistant (Phase 5a, proposal A.7). Talks to api.py over HTTP only.

    .\\.venv\\Scripts\\python api.py [--demo]
    .\\.venv\\Scripts\\streamlit run demo_ui.py        # API_URL, default http://127.0.0.1:8000

Public demo (deploy/hf_space): DEMO_ACCESS_CODE asks for a code first, SAMPLES_DIR offers sample invoices
to download, ACCEPT_IMAGES=0 hides photo upload (no GPU to read photos).
"""

from __future__ import annotations

import hmac
import os
from pathlib import Path

import requests

from core.schemas import FIELD_LABELS  # plain constants, no agent import

API_URL = os.environ.get("API_URL", "http://127.0.0.1:8000")
DEFAULT_FILE_TEXT = "ghi hóa đơn này"
LABELS = {"approve": "Duyệt", "edit": "Lưu bản sửa", "reject": "Từ chối"}
MONEY_COLUMNS = ("subtotal", "vat_amount", "total_amount")
TIMEOUT_S = 600  # a turn may load the image model or wait on the LLM
ACCESS_CODE = os.environ.get("DEMO_ACCESS_CODE", "")
SAMPLES_DIR = os.environ.get("SAMPLES_DIR", "")
UPLOAD_TYPES = ["xml", "pdf"] + (["jpg", "jpeg", "png"] if os.environ.get("ACCEPT_IMAGES", "1") == "1" else [])


def fmt_vnd(value: int | None) -> str:
    return "" if value is None else f"{value:,}".replace(",", ".")


def _shown(value) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        return fmt_vnd(value)
    return "" if value is None else str(value)


def changed_fields(proposal: dict, form: dict[str, str], category_before: str | None,
                   category_after: str) -> dict[str, str]:
    """Only fields the person actually changed; compared as shown in the form."""
    out = {k: v.strip() for k, v in form.items() if v.strip() != _shown(proposal.get(k)).strip()}
    if category_after and category_after != category_before:
        out["category"] = category_after
    return out


def code_ok(entered: str, expected: str) -> bool:
    return not expected or hmac.compare_digest(entered.strip().encode(), expected.encode())


def meta_line(r: dict) -> str:
    parts = [f"hiểu là: {r['understood']}"] if r.get("understood") else []
    parts += list(r.get("tools_used") or [])
    parts.append(f"{r['ms'] / 1000:.1f}".replace(".", ",") + " s")
    if r.get("trace_url"):
        parts.append(f"[trace]({r['trace_url']})")
    return " · ".join(parts)


def main() -> None:
    import streamlit as st

    st.set_page_config(page_title="Trợ lý kế toán")
    ss = st.session_state
    ss.setdefault("history", [])  # (role, text, meta)
    ss.setdefault("pending", None)
    ss.setdefault("thread_id", None)
    ss.setdefault("conversation_id", None)  # chat memory on the API side: the last 3 turns of this chat
    ss.setdefault("error", None)
    if not ss.get("authed"):
        if not ACCESS_CODE:
            ss.authed = True
        else:
            st.title("Trợ lý kế toán · bản demo")
            entered = st.text_input("Mã truy cập", type="password")
            if not entered:
                st.stop()
            if not code_ok(entered, ACCESS_CODE):
                st.error("Mã truy cập không đúng.")
                st.stop()
            ss.authed = True
            st.rerun()

    def call(method: str, path: str, **kw) -> dict | None:
        try:
            resp = requests.request(method, API_URL + path, timeout=TIMEOUT_S, **kw)
        except requests.ConnectionError:
            ss.error = f"Chưa kết nối được api.py ở {API_URL}; chạy .\\.venv\\Scripts\\python api.py"
            return None
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail")
            except ValueError:
                detail = resp.text
            ss.error = detail if isinstance(detail, str) else str(detail)
            return None
        return resp.json()

    def take(r: dict | None) -> None:
        if r is None:
            return
        ss.pending, ss.thread_id = r["pending"], r["thread_id"] if r["pending"] else None
        ss.conversation_id = r.get("conversation_id") or ss.conversation_id
        if r["pending"] and r["pending"]["type"] == "clarify":
            ss.history.append(("assistant", r["pending"]["question"], meta_line(r)))
        elif r["reply"]:
            ss.history.append(("assistant", r["reply"], meta_line(r)))

    health = call("GET", "/health")
    if health is None:
        st.error(ss.error)
        st.stop()
    st.title("Trợ lý kế toán" + (" · sổ demo" if health["demo"] else ""))
    if ss.error:
        st.error(ss.error)
        ss.error = None

    chat_tab, ledger_tab = st.tabs(["Chat", "Sổ"])

    with chat_tab:
        for role, text, meta in ss.history:
            with st.chat_message(role):
                st.markdown(text.replace("\n", "  \n"))
                if meta:
                    st.caption(meta)

        p = ss.pending
        if p and p["type"] == "review":
            _review_card(st, ss, p, call, take)
        elif p and p["type"] == "clarify":
            if st.button("Bỏ lượt"):
                ss.pending = ss.thread_id = None
                st.rerun()
            answer = st.chat_input("Trả lời câu hỏi...")
            if answer:
                ss.history.append(("user", answer, ""))
                take(call("POST", "/resume", json={"thread_id": ss.thread_id, "answer": {"text": answer}}))
                st.rerun()
        else:
            if ss.history and st.button("Cuộc trò chuyện mới"):
                ss.history, ss.conversation_id = [], None
                st.rerun()
            if SAMPLES_DIR:
                _samples(st, Path(SAMPLES_DIR))
            upload = st.file_uploader(f"Hóa đơn ({', '.join(UPLOAD_TYPES)})", type=UPLOAD_TYPES)
            text = st.chat_input("Gõ câu hỏi hoặc lệnh...")
            send_file = upload is not None and st.button(f"Gửi {upload.name}")
            if text or send_file:
                text = text or DEFAULT_FILE_TEXT
                files = {"file": (upload.name, upload.getvalue())} if upload is not None else None
                ss.history.append(("user", text + (f"  \n📎 {upload.name}" if upload else ""), ""))
                with st.spinner("Đang xử lý..."):
                    data = {"text": text} | ({"conversation_id": ss.conversation_id} if ss.conversation_id else {})
                    take(call("POST", "/turn", data=data, files=files))
                st.rerun()

    with ledger_tab:
        st.button("Làm mới")  # any click reruns the script, which reads the ledger again
        data = call("GET", "/entries", params={"limit": 50})
        if data is None:
            st.error(ss.error)
            ss.error = None
        else:
            rows = [{**e, **{c: fmt_vnd(e.get(c)) for c in MONEY_COLUMNS}} for e in data["entries"]]
            st.caption(f"Tổng {data['total']} bút toán, hiện {len(rows)} mới nhất.")
            st.dataframe(rows, hide_index=True, width="stretch")


def _samples(st, folder: Path) -> None:
    with st.expander("Hóa đơn mẫu để thử (dữ liệu giả, mọi người dùng chung một sổ demo)"):
        for f in sorted(folder.iterdir()):
            st.download_button(f.name, f.read_bytes(), file_name=f.name, key=f"sample-{f.name}")


def _review_card(st, ss, p: dict, call, take) -> None:
    proposal = p["proposal"]
    st.warning(p.get("reasons_text") or "Cần duyệt trước khi ghi sổ: " + (", ".join(p["reasons"]) or "-"))
    if "patch" in proposal:  # edit of an existing entry: before/after only
        st.json({"trước": proposal["before"], "sửa thành": {FIELD_LABELS.get(k, k): v for k, v in proposal["patch"].items()}})
        form, category_before, category_after = {}, None, ""
        clicked = [a for a, col in zip(p["allowed"], st.columns(len(p["allowed"]) + 1)) if col.button(LABELS[a])]
    else:
        category_before = (p.get("category") or {}).get("name")
        cats = (call("GET", "/categories") or {}).get("categories") or ([category_before] if category_before else [])
        with st.form("review"):
            form = {k: st.text_input(FIELD_LABELS.get(k, k), _shown(v)) for k, v in proposal.items()}
            category_after = st.selectbox("danh mục", cats, index=cats.index(category_before)
                                          if category_before in cats else 0) if cats else ""
            cols = st.columns(len(p["allowed"]))
            clicked = [a for a, col in zip(p["allowed"], cols) if col.form_submit_button(LABELS[a])]
    if st.button("Bỏ lượt"):
        ss.pending = ss.thread_id = None
        st.rerun()
    if not clicked:
        return
    action = clicked[0]
    answer = {"action": action}
    if action == "edit":
        fields = changed_fields(proposal, form, category_before, category_after)
        if not fields:
            st.warning("Chưa sửa trường nào.")
            return
        answer["fields"] = fields
    ss.history.append(("user", LABELS[action] + (f": {answer['fields']}" if action == "edit" else ""), ""))
    with st.spinner("Đang xử lý..."):
        take(call("POST", "/resume", json={"thread_id": ss.thread_id, "answer": answer}))
    st.rerun()


if __name__ == "__main__":
    main()
