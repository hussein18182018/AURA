import os

import pytest
from pydantic import ValidationError

from config.settings import Settings, get_settings


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith("AURA_"):
            monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_defaults_with_missing_env_vars():
    settings = Settings(_env_file=None)
    assert settings.ollama_host == "http://localhost:11434"
    assert settings.dense_model == "qwen3:8b"
    assert settings.moe_model == "qwen3:14b"
    assert settings.embedding_model == "sentence-transformers/all-MiniLM-L6-v2"
    assert settings.port == 8000
    assert settings.host == "0.0.0.0"
    assert settings.moe_threshold == 0.6
    assert settings.hybrid_threshold == 0.85
    assert settings.memory_score_floor == 0.35
    assert settings.code_exec_timeout_s == 8


def test_env_overrides_are_parsed(monkeypatch):
    monkeypatch.setenv("AURA_DENSE_MODEL", "custom:7b")
    monkeypatch.setenv("AURA_MOE_THRESHOLD", "0.7")
    monkeypatch.setenv("AURA_PORT", "9001")
    monkeypatch.setenv("AURA_HOST", "127.0.0.1")
    settings = Settings(_env_file=None)
    assert settings.dense_model == "custom:7b"
    assert settings.moe_threshold == 0.7
    assert settings.port == 9001
    assert settings.host == "127.0.0.1"


def test_invalid_port_is_rejected(monkeypatch):
    monkeypatch.setenv("AURA_PORT", "not-a-port")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_invalid_float_is_rejected(monkeypatch):
    monkeypatch.setenv("AURA_DENSE_TEMPERATURE", "warm")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_get_settings_caches_and_respects_env(monkeypatch):
    monkeypatch.setenv("AURA_MOE_MODEL", "cached:model")
    first = get_settings()
    assert first.moe_model == "cached:model"
    monkeypatch.setenv("AURA_MOE_MODEL", "changed:model")
    assert get_settings().moe_model == "cached:model"
    get_settings.cache_clear()
    assert get_settings().moe_model == "changed:model"
