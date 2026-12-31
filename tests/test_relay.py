from headlines import relay


def test_server_session_defaults_to_impersonated_browser(monkeypatch):
    calls = []
    monkeypatch.delenv("INGEST_ORIGIN_IP", raising=False)
    monkeypatch.setattr(relay.requests, "Session",
                        lambda **kwargs: calls.append(kwargs) or object())

    relay._server_session("https://pressprism.com")

    assert calls == [{"impersonate": "chrome"}]


def test_server_session_can_resolve_public_host_to_origin(monkeypatch):
    options = []
    calls = []

    class FakeCurl:
        def setopt(self, option, value):
            options.append((option, value))

    monkeypatch.setenv("INGEST_ORIGIN_IP", "192.0.2.10")
    monkeypatch.setattr(relay, "Curl", FakeCurl)
    monkeypatch.setattr(relay.requests, "Session",
                        lambda **kwargs: calls.append(kwargs) or object())

    relay._server_session("https://pressprism.com")

    assert options == [(relay.CurlOpt.RESOLVE,
                        [b"pressprism.com:443:192.0.2.10"])]
    assert calls == [{"curl": calls[0]["curl"], "impersonate": "chrome"}]
    assert isinstance(calls[0]["curl"], FakeCurl)


def test_server_session_rejects_invalid_ingest_url(monkeypatch):
    monkeypatch.setenv("INGEST_ORIGIN_IP", "192.0.2.10")

    try:
        relay._server_session("not-a-url")
    except ValueError as exc:
        assert "invalid INGEST_URL" in str(exc)
    else:
        raise AssertionError("invalid ingest URL was accepted")
