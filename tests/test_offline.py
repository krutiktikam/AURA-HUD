import asyncio
import socket
import time

import httpx
import network_guard
import pytest
from fake_ollama import fake_ollama  # noqa: F401
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.config import Settings, validate_loopback_url
from backend.main import app
from backend.utils.ollama_client import OllamaClient


async def _noop_sleep(_delay: float) -> None:
    return None


@pytest.mark.parametrize(
    ("url", "accepted"),
    [
        ("http://127.0.0.1:11434", True),
        ("http://localhost:11434", True),
        ("http://[::1]:11434", True),
        ("https://127.0.0.1:11434", True),
        ("http://example.com:11434", False),
        ("http://127.0.0.1.evil.com", False),
        ("http://192.0.2.1:11434", False),
        ("ftp://127.0.0.1", False),
        ("http://127.0.0.1@evil.com", False),
        ("", False),
    ],
)
def test_ollama_url_must_be_loopback(url: str, accepted: bool):
    if accepted:
        assert validate_loopback_url(url) == url
        assert Settings(OLLAMA_BASE_URL=url).OLLAMA_BASE_URL == url
    else:
        with pytest.raises(ValueError):
            validate_loopback_url(url)
        with pytest.raises(ValidationError):
            Settings(OLLAMA_BASE_URL=url)


def test_error_message_does_not_echo_the_url():
    with pytest.raises(ValueError) as val_exc:
        validate_loopback_url("http://evil.com:11434")
    assert "evil.com" not in str(val_exc.value)

    with pytest.raises(ValidationError) as settings_exc:
        Settings(OLLAMA_BASE_URL="http://evil.com:11434")
    assert "evil.com" not in str(settings_exc.value)


def test_ollama_client_rejects_non_loopback_base_url():
    with pytest.raises(ValueError) as exc_info:
        OllamaClient(base_url="http://example.com:11434")
    assert "example.com" not in str(exc_info.value)


def test_guard_is_installed_and_records_blocked_attempts():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(network_guard.NetworkBlockedError):
            sock.connect(("192.0.2.1", 80))
    assert network_guard.consume_blocked() == ["192.0.2.1:80"]


def test_guard_blocks_external_ip_via_socket_connect():
    t0 = time.perf_counter()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(network_guard.NetworkBlockedError):
            sock.connect(("192.0.2.1", 80))
    assert time.perf_counter() - t0 < 1.0
    assert network_guard.consume_blocked() == ["192.0.2.1:80"]


def test_guard_blocks_external_ip_via_create_connection():
    t0 = time.perf_counter()
    with pytest.raises(network_guard.NetworkBlockedError):
        socket.create_connection(("192.0.2.1", 80), timeout=2)
    assert time.perf_counter() - t0 < 1.0
    assert network_guard.consume_blocked() == ["192.0.2.1:80"]


async def test_guard_blocks_external_ip_via_asyncio_open_connection():
    with pytest.raises(network_guard.NetworkBlockedError):
        await asyncio.wait_for(asyncio.open_connection("192.0.2.1", 80), timeout=2)
    assert network_guard.consume_blocked() == ["192.0.2.1:80"]


async def test_guard_blocks_external_ip_via_httpx_async():
    async with httpx.AsyncClient(timeout=2) as http_client:
        with pytest.raises(httpx.ConnectError):
            await http_client.get("http://192.0.2.1/")
    assert network_guard.consume_blocked() == ["192.0.2.1:80"]


def test_guard_blocks_dns_lookup_of_external_hostname():
    t0 = time.perf_counter()
    with pytest.raises(network_guard.NetworkBlockedError):
        socket.getaddrinfo("example.invalid", 80)
    assert time.perf_counter() - t0 < 1.0
    assert network_guard.consume_blocked() == ["example.invalid:80"]


async def test_guard_blocks_dns_lookup_via_asyncio_loop():
    loop = asyncio.get_running_loop()
    with pytest.raises(network_guard.NetworkBlockedError):
        await asyncio.wait_for(loop.getaddrinfo("example.invalid", 80), timeout=2)
    assert network_guard.consume_blocked() == ["example.invalid:80"]


def test_blocked_attempts_are_recorded_in_order_and_cleared():
    t0 = time.perf_counter()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(network_guard.NetworkBlockedError):
            sock.connect(("192.0.2.1", 80))
    with pytest.raises(network_guard.NetworkBlockedError):
        socket.getaddrinfo("example.invalid", 443)
    assert time.perf_counter() - t0 < 1.0
    assert network_guard.consume_blocked() == ["192.0.2.1:80", "example.invalid:443"]
    assert network_guard.consume_blocked() == []


def test_loopback_connection_is_allowed_and_not_recorded():
    t0 = time.perf_counter()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as conn:
            conn.connect(("127.0.0.1", port))
            accepted, _ = server.accept()
            accepted.close()
    assert time.perf_counter() - t0 < 1.0
    assert network_guard.consume_blocked() == []


async def test_health_state_ok_over_real_loopback_socket(fake_ollama):  # noqa: F811
    ollama = OllamaClient(base_url=fake_ollama.base_url, sleep=_noop_sleep)
    try:
        assert await ollama.health_state() == "ok"
    finally:
        await ollama.close()


async def test_generate_stream_over_real_loopback_socket_preserves_order(
    fake_ollama,  # noqa: F811
):
    ollama = OllamaClient(base_url=fake_ollama.base_url, sleep=_noop_sleep)
    try:
        tokens = [token async for token in ollama.generate_stream("hi")]
        assert tokens == ["Hel", "lo ", "there"]
    finally:
        await ollama.close()


def test_agent_query_over_real_loopback_socket(
    client: TestClient, fake_ollama  # noqa: F811
):
    prev_client = getattr(app.state, "ollama_client", None)
    real_client = OllamaClient(base_url=fake_ollama.base_url, sleep=_noop_sleep)
    app.state.ollama_client = real_client
    try:
        res = client.post("/api/agent/query", json={"prompt": "hi"})
        assert res.status_code == 200
        data = res.json()
        assert data["intent"] == "GENERAL_CHAT"
        assert data["response"] == "ok"
    finally:
        app.state.ollama_client = prev_client
        asyncio.run(real_client.close())


def test_api_health_over_real_loopback_socket(
    client: TestClient, fake_ollama  # noqa: F811
):
    prev_client = getattr(app.state, "ollama_client", None)
    real_client = OllamaClient(base_url=fake_ollama.base_url, sleep=_noop_sleep)
    app.state.ollama_client = real_client
    try:
        res = client.get("/api/health")
        assert res.status_code == 200
        assert res.json()["ollama_state"] == "ok"
    finally:
        app.state.ollama_client = prev_client
        asyncio.run(real_client.close())


def test_websocket_chat_over_real_loopback_socket(
    client: TestClient, fake_ollama  # noqa: F811
):
    prev_client = getattr(app.state, "ollama_client", None)
    real_client = OllamaClient(base_url=fake_ollama.base_url, sleep=_noop_sleep)
    app.state.ollama_client = real_client
    try:
        with client.websocket_connect("/api/stt/live") as websocket:
            websocket.send_json({"type": "chat", "prompt": "hi"})
            assert websocket.receive_json() == {"event": "ai_start"}
            assert websocket.receive_json() == {"event": "ai_token", "token": "Hel"}
            assert websocket.receive_json() == {"event": "ai_token", "token": "lo "}
            assert websocket.receive_json() == {"event": "ai_token", "token": "there"}
            assert websocket.receive_json() == {
                "event": "ai_done",
                "full_text": "Hello there",
            }
    finally:
        app.state.ollama_client = prev_client
        asyncio.run(real_client.close())


def test_clipboard_flow_with_guard_active(client: TestClient):
    add_res = client.post(
        "/api/clipboard/add",
        json={"content": "offline guard snippet"},
    )
    assert add_res.status_code == 200
    assert add_res.json()["status"] == "saved"

    search_res = client.get("/api/clipboard/search?q=offline")
    assert search_res.status_code == 200
    assert len(search_res.json()["results"]) == 1

    hist_res = client.get("/api/clipboard/history")
    assert hist_res.status_code == 200
    assert len(hist_res.json()["history"]) == 1

    clear_res = client.post("/api/clipboard/clear")
    assert clear_res.status_code == 200
    assert clear_res.json() == {"status": "cleared", "deleted": 1}
    assert network_guard.consume_blocked() == []


def test_ollama_down_maps_to_503_without_leaving_loopback(client: TestClient):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as closed_sock:
        closed_sock.bind(("127.0.0.1", 0))
        unused_port = closed_sock.getsockname()[1]

    prev_client = getattr(app.state, "ollama_client", None)
    down_client = OllamaClient(
        base_url=f"http://127.0.0.1:{unused_port}",
        sleep=_noop_sleep,
    )
    app.state.ollama_client = down_client
    try:
        res = client.post("/api/agent/query", json={"prompt": "hi"})
        assert res.status_code == 503
    finally:
        app.state.ollama_client = prev_client
        asyncio.run(down_client.close())


async def test_all_fake_ollama_requests_stayed_on_loopback(fake_ollama):  # noqa: F811
    ollama = OllamaClient(base_url=fake_ollama.base_url, sleep=_noop_sleep)
    try:
        assert await ollama.health_state() == "ok"
        assert await ollama.generate("hi") != ""
    finally:
        await ollama.close()

    reqs = fake_ollama.requests
    assert len(reqs) > 0
    assert all(client_ip == "127.0.0.1" for _, _, client_ip in reqs)
    assert network_guard.consume_blocked() == []


def test_stream_skips_empty_final_token(
    client: TestClient, fake_ollama  # noqa: F811
):
    prev_client = getattr(app.state, "ollama_client", None)
    real_client = OllamaClient(base_url=fake_ollama.base_url, sleep=_noop_sleep)

    async def _collect() -> list[str]:
        return [token async for token in real_client.generate_stream("hi")]

    try:
        tokens = asyncio.run(_collect())
        assert tokens == ["Hel", "lo ", "there"]

        app.state.ollama_client = real_client
        with client.websocket_connect("/api/stt/live") as websocket:
            websocket.send_json({"type": "chat", "prompt": "hi"})
            events = []
            while True:
                evt = websocket.receive_json()
                events.append(evt)
                if evt["event"] in ("ai_done", "error"):
                    break
        ai_tokens = [e["token"] for e in events if e["event"] == "ai_token"]
        assert ai_tokens == ["Hel", "lo ", "there"]
        assert all(t != "" for t in ai_tokens)
    finally:
        app.state.ollama_client = prev_client
        asyncio.run(real_client.close())
