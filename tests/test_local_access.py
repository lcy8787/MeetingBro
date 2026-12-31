from pathlib import Path
import socket

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from meetingbro import main
from meetingbro.llm import connection_check
from meetingbro.storage.db import Storage

TOKEN = "t" * 43
EXPORT_TOKEN = "e" * 43
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("MEETINGBRO_BACKEND_TOKEN", TOKEN)
    return TestClient(main.app)


def test_http_access_requires_the_token_and_checks_browser_origin(client, monkeypatch):
    assert client.get("/health").status_code == 401
    assert client.get("/config", headers={"Authorization": TOKEN}).status_code == 401
    assert client.get("/health", headers=AUTH).status_code == 200
    assert client.get("/config", headers={**AUTH, "Origin": main.CLIENT_ORIGIN}).status_code == 200
    assert client.get("/health", headers={**AUTH, "Origin": "null"}).status_code == 403
    preflight = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "Authorization"}
    denied = client.options("/imports/text", headers={**preflight, "Origin": "https://example.test"})
    assert denied.status_code == 400 and "access-control-allow-origin" not in denied.headers
    accepted = client.options("/imports/text", headers={**preflight, "Origin": main.CLIENT_ORIGIN})
    assert accepted.status_code == 200 and accepted.headers["Access-Control-Allow-Origin"] == main.CLIENT_ORIGIN
    monkeypatch.delenv("MEETINGBRO_BACKEND_TOKEN")
    assert client.get("/health", headers=AUTH).status_code == 401


@pytest.mark.parametrize("route", ["/ws/session", "/ws/audio-level"])
def test_websocket_checks_access_before_accepting(route, client):
    protocol = ["meetingbro.v1", f"meetingbro.auth.{TOKEN}"]
    for origin, protocols in [(main.CLIENT_ORIGIN, ["meetingbro.v1"]), ("https://example.test", protocol), ("null", protocol)]:
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect(route, headers={"Origin": origin}, subprotocols=protocols):
                pytest.fail("Unauthorized WebSocket connection was accepted")
        assert closed.value.code == 1008


def test_websocket_negotiates_only_the_nonsecret_protocol(client, monkeypatch):
    monkeypatch.setattr(main.app.state, "sessions", object(), raising=False)
    with client.websocket_connect(
        "/ws/session?session_token=invalid", headers={"Origin": main.CLIENT_ORIGIN},
        subprotocols=["meetingbro.v1", f"meetingbro.auth.{TOKEN}"],
    ) as connection:
        assert connection.accepted_subprotocol == "meetingbro.v1"
        with pytest.raises(WebSocketDisconnect) as closed:
            connection.receive_json()
        assert closed.value.code == 4400


def test_exports_are_contained_unless_authorized_by_the_desktop(client, monkeypatch, tmp_path):
    root = tmp_path / "exports"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    requests = [{"export_root": str(outside)}, {"export_dir": "../outside/new"}]
    try:
        (root / "elsewhere").symlink_to(outside, target_is_directory=True)
        requests.append({"export_dir": "elsewhere/new"})
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
    monkeypatch.setenv("MEETINGBRO_EXPORT_ROOT", str(root))
    monkeypatch.setenv("MEETINGBRO_EXPORT_TOKEN", EXPORT_TOKEN)
    storage = Storage(tmp_path / "export.sqlite")
    try:
        storage.create_meeting("m")
        monkeypatch.setattr(main.app.state, "storage", storage, raising=False)
        route = "/meetings/m/export"
        for request in requests:
            rejected = client.post(route, headers=AUTH, json=request)
            assert rejected.status_code == 400
        assert not list(outside.iterdir())

        for attempt in range(2):
            response = client.post(route, headers=AUTH, json={"export_dir": "local"})
            assert response.status_code == 200
            folder = Path(response.json()["export_dir"])
            assert folder == root / ("local" if not attempt else "local_2")
            assert (folder / "transcript.md").is_file()

        headers = {**AUTH, "X-MeetingBro-Export-Token": EXPORT_TOKEN}
        response = client.post(route, headers=headers, json={"export_dir": str(outside / "selected")})
        assert response.status_code == 200
        assert (outside / "selected" / "transcript.md").is_file()
    finally:
        storage.close()


def test_file_audio_is_opt_in_and_limited_to_wav(monkeypatch, tmp_path):
    monkeypatch.delenv("MEETINGBRO_ALLOW_FILE_SOURCE", raising=False)
    with pytest.raises(ValueError, match="disabled"):
        main._build_audio_source(f"file:{tmp_path / 'sample.wav'}")
    monkeypatch.setenv("MEETINGBRO_ALLOW_FILE_SOURCE", "1")
    with pytest.raises(ValueError, match="WAV"):
        main._build_audio_source(f"file:{tmp_path / 'sample.txt'}")


def test_model_connection_uses_only_validated_addresses(monkeypatch):
    address = (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", 443))
    checked = []

    def resolve(host, port, *, type):
        assert (host, port, type) == ("model.example", 443, socket.SOCK_STREAM)
        return [address]

    def connect(addresses, host, timeout, source_address):
        checked.extend(addresses)

    monkeypatch.setattr(connection_check.socket, "getaddrinfo", resolve)
    monkeypatch.setattr(connection_check, "_connect", connect)
    connection = connection_check._PublicHTTPSHandler._connection("model.example")
    connection._create_connection(("model.example", 443), 1, None)
    assert connection.host == "model.example" and checked == [address]

    monkeypatch.setattr(connection_check.socket, "getaddrinfo", lambda *a, **k: [
        address, (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("127.0.0.1", 443)),
    ])
    with pytest.raises(ValueError, match="public HTTPS"):
        connection_check._PublicHTTPSHandler._connection("model.example")
