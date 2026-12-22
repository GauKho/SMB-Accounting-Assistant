"""Application configuration skeleton (A.14).

Phase 0: config only. No DB connections, no FAISS load, no runtime service wiring.
"""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # OpenAI-compatible endpoint
    openai_base_url: str = ""
    openai_api_key: str = ""
    openai_model: str = ""
    judge_model: str = ""  # eval.judge only; empty = OPENAI_MODEL (a model judging its own answers is lenient)

    # ASR / OCR
    asr_model: str = "vinai/PhoWhisper-small"
    vlm_model: str = "Qwen/Qwen2-VL-2B-Instruct"  # doc anh hoa don tren may (Phase 2b)
    vlm_device: str = "cuda"
    rag_device: str = ""  # "" = thu vien tu chon (nhu cu); "cpu" de nhuong VRAM cho VLM

    # File store
    file_store: str = "local"
    files_dir: Path = Path("data/files")

    # Supabase (only when FILE_STORE=supabase)
    supabase_url: str = ""
    supabase_key: str = ""
    supabase_bucket: str = "invoices"

    # SQLite
    database_path: Path = Path("data/ledger.db")
    report_dialect: str = "sqlite"  # loai SQL cho nhanh truy van tu do; hien chi chay sqlite
    checkpoint_path: Path = Path("data/checkpoints.db")

    # RAG
    vector_store_dir: Path = Path("data/rag")
    embed_model: str = "BAAI/bge-m3"
    rerank_model: str = "BAAI/bge-reranker-v2-m3"
    rag_min_score: float = 0.7  # 0,85 bỏ: trên bộ kiểm riêng từ chối nhầm h17 mà không chặn được câu gần chủ đề (hd06, 0,958)
    rag_max_chunk_chars: int = 1500

    # Ledger flow thresholds (Phase 2a)
    conf_min: float = 0.85
    auto_limit_vnd: int = 5_000_000
    intent_min_conf: float = 0.7
    sql_max_attempts: int = 3  # gen_sql -> run_report tries; 1 = no retry (E3 S0_no_retry)
    sql_samples: int = 1  # SQL drafts per try, majority vote on their results; 1 = no vote (E3 S2_vote = 3)
    max_clarify: int = 2
    max_edit: int = 3
    line_tolerance_vnd: int = 1
    vat_tolerance_vnd: int = 1
    invoice_max_age_days: int = 365
    max_file_mb: int = 10
    demo_max_turns_per_day: int = 0  # public demo: cap on /turn calls per day to protect the LLM quota; 0 = no cap
    pdf_max_pages: int = 5
    # MST (10/13 so) hoac so dinh danh 12 so cua cua hang; trong = BUYER_INFO chi xet co/khong
    shop_tax_id: str = ""

    # Langfuse Cloud tracing; empty keys = tracing off
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_base_url: str = "https://us.cloud.langfuse.com"

    # Logging
    log_dir: Path = Path("logs")

    @property
    def llm_base_url(self) -> str:
        return self.openai_base_url

    @property
    def llm_api_key(self) -> str:
        return self.openai_api_key

    @property
    def llm_model(self) -> str:
        return self.openai_model


# Safe to construct at import time: all defaults are empty/safe and no secrets are required.
settings = Settings()
