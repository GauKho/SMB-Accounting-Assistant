from agent.mcp_client import get_default_environment


def test_servers_get_the_offline_flag_but_not_api_keys(monkeypatch):
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    env = get_default_environment()
    assert env["HF_HUB_OFFLINE"] == "1"
    assert "OPENAI_API_KEY" not in env
