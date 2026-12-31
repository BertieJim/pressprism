from types import SimpleNamespace

from headlines import config, llm


def test_legacy_deepseek_and_kimi_are_never_selected(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "KEY_FILE", tmp_path / "missing.ke")
    monkeypatch.delenv("FACTLAB_API_KEY", raising=False)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-secret")
    monkeypatch.setenv("KIMI_API_KEY", "kimi-secret")
    monkeypatch.setenv("MINIMAX_API_KEY", "minimax-secret")

    providers = config.get_providers()

    assert [p.name for p in providers] == ["minimax"]
    assert providers[-1].base_url == "https://studyhuyu.com/llm/v1"
    assert providers[-1].model == "minimax-m3"


def test_factlab_and_minimax_are_the_only_providers(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "KEY_FILE", tmp_path / "missing.ke")
    monkeypatch.setenv("FACTLAB_API_KEY", "free-secret")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "paid-deepseek-secret")
    monkeypatch.setenv("KIMI_API_KEY", "paid-kimi-secret")
    monkeypatch.setenv("MINIMAX_API_KEY", "minimax-secret")

    providers = config.get_providers()

    assert [p.name for p in providers] == ["factlab", "minimax"]
    assert providers[0].base_url == "https://gpt.fact-lab.work/v1"
    assert providers[0].model == "deepseek-v4-flash"


def test_factlab_request_omits_json_mode(monkeypatch):
    captured = {}

    class FakeCompletions:
        def create(self, **kwargs):
            captured.update(kwargs)
            message = SimpleNamespace(content='{"ok": true}')
            return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    class FakeOpenAI:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=FakeCompletions())

    provider = config.Provider(
        "factlab", "https://gpt.fact-lab.work/v1",
        "deepseek-v4-flash", "secret")
    monkeypatch.setattr(llm, "get_providers", lambda: [provider])
    monkeypatch.setattr(llm, "OpenAI", FakeOpenAI)
    monkeypatch.delenv("FACTLAB_MAX_TOKENS", raising=False)

    assert llm._chat("system", "user") == {"ok": True, "_llm": "factlab"}
    assert "response_format" not in captured
    assert captured["max_tokens"] == 16384


def test_factlab_failure_opens_circuit_and_uses_minimax(monkeypatch):
    calls = []
    factlab = config.Provider("factlab", "https://factlab.test/v1", "free", "f")
    minimax = config.Provider("minimax", "https://minimax.test/v1", "backup", "m")

    class FakeCompletions:
        def __init__(self, provider):
            self.provider = provider

        def create(self, **kwargs):
            calls.append(self.provider)
            if self.provider == "factlab":
                raise RuntimeError("model pool unavailable")
            message = SimpleNamespace(content='{"ok": true}')
            return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    class FakeOpenAI:
        def __init__(self, **kwargs):
            provider = "factlab" if "factlab" in kwargs["base_url"] else "minimax"
            self.chat = SimpleNamespace(completions=FakeCompletions(provider))

    monkeypatch.setattr(llm, "get_providers", lambda: [factlab, minimax])
    monkeypatch.setattr(llm, "OpenAI", FakeOpenAI)
    monkeypatch.setenv("FACTLAB_FAILURE_COOLDOWN", "600")
    monkeypatch.setattr(llm, "_factlab_cooldown_until", 0.0)

    assert llm._chat("system", "first")["_llm"] == "minimax"
    assert llm._chat("system", "second")["_llm"] == "minimax"
    assert calls == ["factlab", "minimax", "minimax"]


def test_factlab_discovers_replacement_model(monkeypatch):
    calls = []
    provider = config.Provider(
        "factlab", "https://factlab.test/v1", "stale-model", "secret")

    class FakeModels:
        def list(self):
            return SimpleNamespace(data=[SimpleNamespace(id="available-model")])

    class FakeCompletions:
        def create(self, **kwargs):
            calls.append(kwargs["model"])
            if kwargs["model"] == "stale-model":
                raise RuntimeError("model_not_found: model not supported")
            message = SimpleNamespace(content='{"ok": true}')
            return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    class FakeOpenAI:
        def __init__(self, **kwargs):
            self.models = FakeModels()
            self.chat = SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setattr(llm, "get_providers", lambda: [provider])
    monkeypatch.setattr(llm, "OpenAI", FakeOpenAI)
    monkeypatch.setattr(llm, "_factlab_model_override", None)

    result = llm._chat("system", "user")

    assert result == {"ok": True, "_llm": "factlab"}
    assert calls == ["stale-model", "available-model"]
    assert llm._factlab_model_override == "available-model"


def test_extract_json_strips_minimax_thinking():
    text = '<think>Compare {a} with {b}.</think>\n```json\n{"ok": true}\n```'

    assert llm._extract_json(text) == {"ok": True}
