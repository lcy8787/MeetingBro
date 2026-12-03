import io
import json
import urllib.error

from fastapi.testclient import TestClient
import pytest

from meetingbro import main
from meetingbro.llm import openai_compatible
from meetingbro.llm.openai_compatible import OpenAICompatibleClient
from meetingbro.summarization.llm import LLMSummarizer
from meetingbro.translation.llm import LLMTranslator


@pytest.fixture
def http(monkeypatch):
    token = "f" * 43
    monkeypatch.setenv("MEETINGBRO_BACKEND_TOKEN", token)
    return TestClient(main.app, headers={"Authorization": f"Bearer {token}"})


@pytest.fixture
def studio(monkeypatch):
    monkeypatch.setattr(openai_compatible, "_DOTENV_LOADED", True)
    monkeypatch.setenv("MEETINGBRO_LLM_BASE_URL", "http://localhost:1234")
    monkeypatch.setenv("MEETINGBRO_LLM_MODEL", "local/chat-model")
    monkeypatch.setenv("LONGCAT_API_KEY", "unrelated-cloud-key")
    monkeypatch.delenv("MEETINGBRO_LLM_API_KEY", raising=False)
    monkeypatch.delenv("MEETINGBRO_LLM_PROVIDER", raising=False)

    calls = []

    def open_request(request, *, timeout):
        calls.append(request)
        if request.full_url.endswith("/api/v1/models"):
            response = {"models": [
                {"key": "local/chat-model", "type": "llm", "loaded_instances": [{"id": "alias"}]},
                {"key": "embed", "type": "embedding", "loaded_instances": []},
            ]}
        elif request.full_url.endswith("/v1/models"):
            response = {"data": [
                {"id": "local/chat-model"}, {"id": "local/chat-model"}, {"id": "alias"}, {"id": "embed"}, {},
            ]}
        else:
            response = {"choices": [{"finish_reason": "stop", "message": {"content": '{"summary":"OK"}'}}]}
        return io.BytesIO(json.dumps(response).encode())

    monkeypatch.setattr(openai_compatible, "_open_lm_studio", open_request)
    return calls


def test_lm_studio_without_token_uses_json_schema(studio, http):
    config = http.get("/config").json()
    assert config["llm_configured"] is True
    assert config["llm_key_masked"] is None

    client = OpenAICompatibleClient.from_env()
    assert client is not None
    schema = {"type": "object", "properties": {"summary": {"type": "string"}}}
    result = client.chat(
        system="Summarize", user="Sample transcript", max_tokens=256,
        response_schema=schema, single_attempt=True,
    )
    assert json.loads(result) == {"summary": "OK"}
    request, = studio
    assert request.full_url == "http://127.0.0.1:1234/v1/chat/completions"
    assert request.get_header("Authorization") is None
    payload = json.loads(request.data)
    assert payload["model"] == "local/chat-model"
    assert payload["response_format"]["type"] == "json_schema"
    assert payload["response_format"]["json_schema"]["schema"] == schema


def test_custom_port_uses_draft_url_and_token_for_discovery_and_connection(studio, monkeypatch, http):
    draft = {"api_key": "local-token", "base_url": "http://127.0.0.1:4321/v1/"}
    assert http.post("/config/lm-studio-models", json=draft).json() == {"ok": True, "models": ["local/chat-model", "alias"]}
    test = http.post("/config/test-llm", json={**draft, "provider": "lmstudio", "model": "local/chat-model"}).json()
    assert test["ok"] is True
    assert http.get("/config").json()["llm_base_url"] == "http://localhost:1234"

    monkeypatch.setenv("MEETINGBRO_LLM_PROVIDER", "lmstudio")
    monkeypatch.setenv("MEETINGBRO_LLM_BASE_URL", draft["base_url"])
    monkeypatch.setenv("MEETINGBRO_LLM_API_KEY", draft["api_key"])
    client = OpenAICompatibleClient.from_env()
    assert client is not None
    client.chat(system="Translate", user="Hello", max_tokens=20)
    assert [request.full_url for request in studio] == [
        "http://127.0.0.1:4321/v1/models",
        "http://127.0.0.1:4321/api/v1/models",
        "http://127.0.0.1:4321/v1/chat/completions",
        "http://127.0.0.1:4321/v1/chat/completions",
    ]
    assert all(request.get_header("Authorization") == "Bearer local-token" for request in studio)


def test_discovery_supports_servers_without_the_native_model_catalog(studio, monkeypatch):
    open_request = openai_compatible._open_lm_studio

    def older_server(request, *, timeout):
        if request.full_url.endswith("/api/v1/models"):
            raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)
        return open_request(request, timeout=timeout)

    monkeypatch.setattr(openai_compatible, "_open_lm_studio", older_server)
    assert openai_compatible.list_lm_studio_models("http://127.0.0.1:1234/v1", "") == [
        "local/chat-model", "alias", "embed",
    ]


def test_lm_studio_rejects_remote_endpoints_and_requires_a_model(studio, monkeypatch, http):
    endpoint = {"api_key": "local-token", "base_url": "http://127.0.0.1:1234@studio.example:1234/v1"}
    assert not http.post("/config/lm-studio-models", json=endpoint).json()["ok"]
    assert not http.post("/config/test-llm", json={**endpoint, "provider": "lmstudio", "model": "model"}).json()["ok"]

    monkeypatch.setenv("MEETINGBRO_LLM_PROVIDER", "lmstudio")
    monkeypatch.setenv("MEETINGBRO_LLM_BASE_URL", endpoint["base_url"])
    assert OpenAICompatibleClient.from_env() is None
    monkeypatch.setenv("MEETINGBRO_LLM_BASE_URL", "http://127.0.0.1:1234/v1")
    monkeypatch.setenv("MEETINGBRO_LLM_MODEL", "")
    assert OpenAICompatibleClient.from_env() is None
    assert http.get("/config").json()["llm_configured"] is False

    monkeypatch.setenv("OPENAI_API_KEY", "unrelated-sdk-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unrelated-sdk-key")
    assert LLMSummarizer()._ensure_client() is None
    assert LLMTranslator()._ensure_client() is None
    assert not studio


def test_lm_studio_model_discovery_reports_auth_errors(studio, monkeypatch, http):
    def unauthorized(request, *, timeout):
        raise urllib.error.HTTPError(request.full_url, 401, "private provider message", {}, None)

    monkeypatch.setattr(openai_compatible, "_open_lm_studio", unauthorized)
    result = http.post("/config/lm-studio-models", json={
        "api_key": "", "base_url": "http://127.0.0.1:1234/v1",
    }).json()
    assert result == {"ok": False, "models": [], "error": "Check the LM Studio API token in Settings."}


@pytest.mark.parametrize("value, expected", [
    ("", 180), ("later", 180), ("inf", 180), ("nan", 180), ("0", 180), ("-10", 180),
    ("0.01", 1), ("12.5", 12.5), ("9999", 600),
])
def test_invalid_timeout_uses_provider_default_with_finite_bounds(studio, monkeypatch, value, expected):
    monkeypatch.setenv("MEETINGBRO_LLM_TIMEOUT_SECONDS", value)
    assert OpenAICompatibleClient.from_env()._cfg.timeout_seconds == expected


def test_connection_reuses_configured_key_only_for_its_endpoint(studio, monkeypatch, http):
    monkeypatch.setenv("MEETINGBRO_LLM_API_KEY", "configured-local-key")
    params = {"provider": "lmstudio", "model": "local/chat-model"}
    for endpoint in ["http://127.0.0.1:1234/v1", "http://127.0.0.1:4321/v1"]:
        assert http.post("/config/test-llm", json={**params, "base_url": endpoint}).json()["ok"]
    assert [req.get_header("Authorization") for req in studio] == ["Bearer configured-local-key", None]
