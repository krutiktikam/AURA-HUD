"""In-process fake Ollama HTTP server bound strictly to 127.0.0.1 for offline E2E tests."""
import http.server
import json
import socketserver
import threading
from typing import List, Optional, Tuple

import pytest

from backend.config import settings

_STREAM_TOKENS = ("Hel", "lo ", "there")


class _LoopbackThreadingHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self) -> None:
        # Call TCPServer.server_bind directly to skip HTTPServer's reverse-DNS getfqdn call.
        socketserver.TCPServer.server_bind(self)
        self.server_name = "127.0.0.1"
        self.server_port = self.server_address[1]


class FakeOllama:
    """Fake Ollama HTTP server recording only (method, path, client_ip) tuples."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._requests: List[Tuple[str, str, str]] = []
        self._server: Optional[_LoopbackThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def _record(self, method: str, path: str, client_ip: str) -> None:
        with self._lock:
            self._requests.append((method, path, client_ip))

    @property
    def requests(self) -> List[Tuple[str, str, str]]:
        with self._lock:
            return list(self._requests)

    @property
    def base_url(self) -> str:
        if self._server is None:
            raise RuntimeError("FakeOllama server is not started")
        return f"http://127.0.0.1:{self._server.server_port}"

    def start(self) -> None:
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, format: str, *args: object) -> None:
                return None

            def _send_json(self, status: int, payload: dict) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                parent._record("GET", self.path, self.client_address[0])
                if self.path == "/api/tags":
                    self._send_json(200, {"models": [{"name": settings.OLLAMA_MODEL}]})
                    return
                self._send_json(404, {"error": "not found"})

            def do_POST(self) -> None:
                parent._record("POST", self.path, self.client_address[0])
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length) if length > 0 else b"{}"
                if self.path != "/api/generate":
                    self._send_json(404, {"error": "not found"})
                    return

                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
                if body.get("stream") is True:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.end_headers()
                    for token in _STREAM_TOKENS:
                        payload = json.dumps({"response": token, "done": False})
                        line = payload.encode("utf-8") + b"\n"
                        self.wfile.write(line)
                        self.wfile.flush()
                    done_line = json.dumps({"response": "", "done": True}).encode("utf-8") + b"\n"
                    self.wfile.write(done_line)
                    self.wfile.flush()
                    return

                reply = json.dumps({
                    "response": "ok",
                    "intent": "GENERAL_CHAT",
                    "confidence": 0.9,
                })
                self._send_json(200, {"response": reply, "done": True})

        self._server = _LoopbackThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


@pytest.fixture
def fake_ollama():
    server = FakeOllama()
    server.start()
    try:
        yield server
    finally:
        server.stop()
