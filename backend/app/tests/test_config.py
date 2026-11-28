from backend.app import config


def test_model_api_key_dotenv_alias(monkeypatch) -> None:
    monkeypatch.setattr(config, "_DOTENV", {"MODEL_API_KEY": "test-key"})
    for name in ("LLM_API_KEY", "MELO_LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    settings = config.Settings()

    assert settings.llm_api_key == "test-key"
