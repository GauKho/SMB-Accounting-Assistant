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

    # ASR / OCR
    asr_model: str = "vinai/PhoWhisper-small"
    ocr_mode: str = "pipeline"

    # File store
    file_store: str = "local"
    files_dir: Path = Path("data/files")

    # Supabase (only when FILE_STORE=supabase)
    supabase_url: str = ""
    supabase_key: str = ""
    supabase_bucket: str = "invoices"

    # SQLite
    database_path: Path = Path("data/ledger.db")
    checkpoint_path: Path = Path("data/checkpoints.db")

    # RAG
    vector_store_dir: Path = Path("data/rag")
    embed_model: str = "BAAI/bge-m3"
    rerank_model: str = "BAAI/bge-reranker-v2-m3"
    rag_min_score: float = 0.7
    rag_max_chunk_chars: int = 1500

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
