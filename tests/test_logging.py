import json
import logging
import re
import secrets
from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.logging_setup import (
    JsonFormatter,
    RedactFilter,
    configure_logging,
    request_id_var,
)
from backend.main import app
from backend.utils.ollama_client import OllamaClient


def test_json_formatter_emits_valid_json_with_required_keys():
    formatter = JsonFormatter()
    token = request_id_var.set("req-123")
    try:
        record = logging.LogRecord(
            name="test.logger",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hello %s",
            args=("world",),
            exc_info=None,
        )
        record.event = "request"
        record.method = "GET"
        record.path = "/api/health"
        record.status = 200
        record.duration_ms = 2.5

        line = formatter.format(record)
    finally:
        request_id_var.reset(token)

    assert "\n" not in line
    payload = json.loads(line)
    assert set(["ts", "level", "logger", "msg", "request_id"]).issubset(payload.keys())
    datetime.fromisoformat(payload["ts"].replace("Z", "+00:00"))
    assert payload["level"] == "INFO"
    assert payload["logger"] == "test.logger"
    assert payload["msg"] == "hello world"
    assert payload["request_id"] == "req-123"
    assert payload["event"] == "request"
    assert payload["method"] == "GET"
    assert payload["path"] == "/api/health"
    assert payload["status"] == 200
    assert payload["duration_ms"] == 2.5
    assert "error_type" not in payload


def test_redact_filter_masks_bearer_hex_and_token_value(
    monkeypatch: pytest.MonkeyPatch,
):
    fake_auth_header = "Bearer " + secrets.token_urlsafe(24)
    fake_hex_value = secrets.token_hex(32)
    fake_env_value = secrets.token_urlsafe(36)
    monkeypatch.setenv("AURA_API_TOKEN", fake_env_value)

    flt = RedactFilter()
    formatter = JsonFormatter()

    record = logging.LogRecord(
        name="redact.test",
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg=f"auth={fake_auth_header} hex={fake_hex_value} raw={fake_env_value}",
        args=(),
        exc_info=None,
    )
    record.path = f"/check/{fake_env_value}"

    assert flt.filter(record) is True
    formatted = formatter.format(record)
    payload = json.loads(formatted)

    assert fake_auth_header.split(" ", 1)[1] not in formatted
    assert fake_hex_value not in formatted
    assert fake_env_value not in formatted
    assert payload["msg"].count("[REDACTED]") == 3
    assert payload["path"] == "/check/[REDACTED]"


def test_configure_logging_is_idempotent():
    root = logging.getLogger()
    try:
        configure_logging("DEBUG")
        assert len(root.handlers) == 1
        assert root.level == logging.DEBUG

        configure_logging("INFO")
        assert len(root.handlers) == 1
        assert root.level == logging.INFO

        configure_logging("NOT_A_VALID_LEVEL")
        assert len(root.handlers) == 1
        assert root.level == logging.INFO
        assert isinstance(root.handlers[0].formatter, JsonFormatter)
        assert any(isinstance(f, RedactFilter) for f in root.handlers[0].filters)
    finally:
        configure_logging("INFO")


def test_response_has_request_id_header(client: TestClient):
    res = client.get("/api/health")
    assert res.status_code == 200
    req_id = res.headers.get("X-Request-ID")
    assert req_id is not None
    assert re.fullmatch(r"[0-9a-f]{32}", req_id)


def test_valid_incoming_request_id_is_echoed(client: TestClient):
    res = client.get("/api/health", headers={"X-Request-ID": "trace-abc_123.ok"})
    assert res.status_code == 200
    assert res.headers.get("X-Request-ID") == "trace-abc_123.ok"


def test_invalid_incoming_request_id_is_replaced(client: TestClient):
    invalid_id = "bad id with spaces/and\x7fchars"
    res = client.get("/api/health", headers={"X-Request-ID": invalid_id})
    assert res.status_code == 200
    req_id = res.headers.get("X-Request-ID")
    assert req_id != invalid_id
    assert re.fullmatch(r"[0-9a-f]{32}", req_id)


def test_request_log_has_method_path_status_duration(
    client: TestClient, caplog: pytest.LogCaptureFixture
):
    formatter = JsonFormatter()
    with caplog.at_level(logging.DEBUG):
        res = client.get("/api/health", headers={"X-Request-ID": "req-health-1"})
    assert res.status_code == 200

    request_logs = []
    for record in caplog.records:
        payload = json.loads(formatter.format(record))
        if payload.get("event") == "request" and payload.get("request_id") == "req-health-1":
            request_logs.append(payload)

    assert len(request_logs) == 1
    entry = request_logs[0]
    assert entry["method"] == "GET"
    assert entry["path"] == "/api/health"
    assert entry["status"] == 200
    assert isinstance(entry["duration_ms"], (int, float))
    assert entry["duration_ms"] >= 0


def test_query_string_never_logged(
    client: TestClient, caplog: pytest.LogCaptureFixture
):
    formatter = JsonFormatter()
    with caplog.at_level(logging.DEBUG):
        res = client.get("/api/clipboard/search?q=SECRET-MARKER-QRY")
    assert res.status_code == 200

    server_records = [
        r for r in caplog.records if not r.name.startswith(("httpx", "httpcore"))
    ]
    assert len(server_records) >= 1
    for record in server_records:
        line = formatter.format(record)
        assert "SECRET-MARKER-QRY" not in line


def test_clipboard_flow_logs_no_content(
    client: TestClient, caplog: pytest.LogCaptureFixture
):
    marker = "UNIQUE_LOGGING_CLIPBOARD_MARKER_55219"
    formatter = JsonFormatter()
    with caplog.at_level(logging.DEBUG):
        client.post("/api/clipboard/add", json={"content": marker})
        client.get("/api/clipboard/search?q=UNIQUE_LOGGING_CLIPBOARD")
        client.get("/api/clipboard/history")
        client.post("/api/clipboard/clear")

    for record in caplog.records:
        line = formatter.format(record)
        assert marker not in line


def test_unauthorized_request_does_not_log_token(
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
    real_token = "real_logging_secret_token_1234567890_abcdef"
    wrong_token = "wrong_logging_secret_token_0987654321_fedcba"
    monkeypatch.setenv("AURA_API_TOKEN", real_token)
    app.state.api_token = real_token

    formatter = JsonFormatter()
    raw_client = TestClient(app, base_url="http://127.0.0.1")

    with caplog.at_level(logging.DEBUG):
        bad_res = raw_client.get(
            "/api/health", headers={"Authorization": f"Bearer {wrong_token}"}
        )
        ok_res = raw_client.get(
            "/api/health", headers={"Authorization": f"Bearer {real_token}"}
        )

    assert bad_res.status_code == 401
    assert ok_res.status_code == 200

    for record in caplog.records:
        line = formatter.format(record)
        assert real_token not in line
        assert wrong_token not in line


def test_exception_text_not_logged(
    client: TestClient, caplog: pytest.LogCaptureFixture
):
    secret_exc_detail = "SENSITIVE_CONNECT_ERROR_INTERNAL_URI_9911"

    async def _noop_sleep(_delay: float) -> None:
        return None

    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(secret_exc_detail, request=request)

    app.state.ollama_client = OllamaClient(
        transport=httpx.MockTransport(failing_handler),
        sleep=_noop_sleep,
    )

    formatter = JsonFormatter()
    with caplog.at_level(logging.DEBUG):
        res = client.post("/api/agent/query", json={"prompt": "hello"})

    assert res.status_code == 503

    error_types = []
    for record in caplog.records:
        line = formatter.format(record)
        assert secret_exc_detail not in line
        payload = json.loads(line)
        if "error_type" in payload:
            error_types.append(payload["error_type"])

    assert "ConnectError" in error_types
