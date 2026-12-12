import socket

import network_guard
import pytest
from pydantic import ValidationError

from backend.config import Settings, validate_loopback_url
from backend.utils.ollama_client import OllamaClient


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
