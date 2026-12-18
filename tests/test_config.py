from config import Settings


def test_settings_has_a14_fields_with_safe_defaults(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.chdir(tmp_path)

    s = Settings(_env_file=None)

    assert s.openai_base_url == ""
    assert s.openai_api_key == ""
    assert s.openai_model == ""
    assert s.file_store == "local"
    assert str(s.files_dir).endswith("data\\files") or str(s.files_dir).endswith("data/files")
    assert str(s.database_path).endswith("data\\ledger.db") or str(s.database_path).endswith("data/ledger.db")
    assert str(s.checkpoint_path).endswith("data\\checkpoints.db") or str(s.checkpoint_path).endswith("data/checkpoints.db")
    assert str(s.vector_store_dir).endswith("data\\rag") or str(s.vector_store_dir).endswith("data/rag")
    assert s.embed_model == "BAAI/bge-m3"
    assert s.rerank_model == "BAAI/bge-reranker-v2-m3"
    assert s.rag_min_score == 0.85


def test_settings_llm_alias_properties():
    s = Settings(openai_base_url="https://example.test/v1", openai_api_key="k", openai_model="m", _env_file=None)

    assert s.llm_base_url == "https://example.test/v1"
    assert s.llm_api_key == "k"
    assert s.llm_model == "m"


def test_settings_ledger_flow_thresholds():
    s = Settings(_env_file=None)
    assert s.conf_min == 0.85
    assert s.auto_limit_vnd == 5_000_000
