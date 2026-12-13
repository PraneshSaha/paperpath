from __future__ import annotations

import pytest

from paperpath.llm import registry as reg


def test_catalogue_is_generated_from_pydantic_ai():
    cat = {p.id: p for p in reg.api_provider_catalogue()}
    for must in ("anthropic", "openai", "xai", "google", "deepseek", "openrouter"):
        assert cat[must].installed, must
    assert "openai-codex" not in cat and "ollama" not in cat  # not API-key providers
    missing = [p for p in cat.values() if not p.installed]
    assert all(p.install_hint and p.install_hint.startswith("uv add") for p in missing)


@pytest.mark.parametrize(
    ("provider", "model", "cls"),
    [
        ("anthropic", "claude-sonnet-5-5", "AnthropicModel"),
        ("openai", "gpt-5", "OpenAIResponsesModel"),
        ("xai", "grok-4", "XaiModel"),
        ("google", "gemini-2.5-pro", "GoogleModel"),
        ("deepseek", "deepseek-chat", "DeepSeekChatModel"),
    ],
)
def test_generic_api_build(provider, model, cls, memory_keyring):
    from paperpath.services import secrets

    secrets.set_secret("provider:t", "sk-test-key-123456")
    m = reg.build_model(
        reg.ProviderConfig(kind="api", provider=provider, model=model, name=provider, secret_ref="provider:t")
    )
    assert type(m).__name__ == cls and m.model_name == model


def test_api_without_key_is_a_clear_error():
    with pytest.raises(reg.ProviderError, match="no API key"):
        reg.build_model(reg.ProviderConfig(kind="api", provider="anthropic", model="x", name="a"))


def test_ollama_build():
    m = reg.build_model(reg.ProviderConfig(kind="ollama", model="qwen3:1.7b", name="local"))
    assert type(m).__name__ == "OpenAIChatModel" and m.model_name == "qwen3:1.7b"


def test_codex_not_logged_in(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    with pytest.raises(reg.ProviderError, match="codex login"):
        reg.build_model(reg.ProviderConfig(kind="codex", model="gpt-5", name="codex"))


def test_codex_api_key_login_is_explained(tmp_path, monkeypatch):
    import json

    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "auth.json").write_text(json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-x"}))
    st = reg.codex_login_status()
    assert st["logged_in"] and not st["usable"] and st["mode"] == "apikey"
    assert "sk-x" not in json.dumps(st)
    with pytest.raises(reg.ProviderError, match="ChatGPT account"):
        reg.build_model(reg.ProviderConfig(kind="codex", model="gpt-5", name="codex"))


def test_codex_chatgpt_login_detected(tmp_path, monkeypatch):
    import json

    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "auth.json").write_text(json.dumps({"tokens": {"access_token": "a"}}))
    assert reg.codex_login_status()["usable"]


@pytest.mark.parametrize(
    ("kw", "field"),
    [
        ({"kind": "api", "model": "m"}, "provider"),
        ({"kind": "api", "provider": "anthropic"}, "model"),
        ({"kind": "ollama"}, "model"),
    ],
)
def test_config_validation_names_the_missing_field(kw, field):
    with pytest.raises(ValueError, match=f"needs `{field}`"):
        reg.ProviderConfig(name="x", **kw)
    reg.ProviderConfig(name="x", **{**kw, field: "filled"})  # supplying exactly that field fixes it


def test_dev_test_provider_only_in_dev(monkeypatch):
    cfg = reg.ProviderConfig(kind="api", provider="test", model="fake", name="Fake")
    monkeypatch.setattr(reg, "dev_mode", lambda: False)
    with pytest.raises(reg.ProviderError, match="only in dev mode"):
        reg.build_model(cfg)
    monkeypatch.setattr(reg, "dev_mode", lambda: True)
    assert type(reg.build_model(cfg)).__name__ == "FunctionModel"  # dev fake that answers the probes
