![CI](https://github.com/krutiktikam/AURA-HUD/actions/workflows/ci.yml/badge.svg)

# AURA HUD

A Windows desktop AI assistant, built as an engineering project. A Tauri v2 (Rust) shell hosts a React UI shaped like a Dynamic Island. The UI talks to a local Python (FastAPI) backend, which uses a locally running Ollama model for chat. Faster-Whisper speech-to-text exists in the backend.

**Status: work in progress, not yet packaged.** Read [Known limitations](#known-limitations) before relying on anything here.

## What works today

- **Dynamic Island UI.** A pill pinned to the top center of the primary monitor. It shows backend status (ready, degraded, restarting, failed). `Ctrl+Shift+A` or the tray icon expands it. `Esc` or the close button collapses it. It also collapses when you click another window. While collapsed it is click-through, and a manual collapse restores focus to the window you were in.
- **Chat.** Prompts stream token by token over a WebSocket to Ollama.
- **Clipboard.** When you expand the island, the current clipboard text is read, classified (text, code, JSON, URL) and offered as action chips (summarize, explain, and so on). History is off until you turn on "Save clipboard history". Once on, it is stored in SQLite (WAL mode) with Clear, a retention window and a size cap.
- **Stats.** CPU, RAM and disk usage from `psutil`.
- **Controls.** An optional "Voice replies" toggle (off by default) that uses the browser's speech synthesis restricted to local voices, and a Quit button.
- **Backend reliability.** A Rust supervisor starts the Python backend, waits for health, restarts it with exponential backoff, stops after a run of failed starts, refuses to start if port 8000 is taken, and uses a Windows Job Object so child processes die with the app (verified by hand in a dev build). `GET /api/health` reports Ollama, speech-to-text and database state.

## Architecture

```mermaid
graph LR
    UI["React UI in Tauri webview"] -->|"invoke: token, clipboard read, window mode"| Rust["Tauri Rust core: hotkey, tray, supervisor"]
    Rust -->|"spawns, restarts, Job Object"| API["FastAPI backend 127.0.0.1:8000"]
    UI -->|"HTTP and WebSocket, bearer token"| API
    API --> Ollama["Ollama on localhost"]
    API --> STT["Faster-Whisper"]
    API --> DB[("SQLite WAL: clipboard history")]
```

## Security model

The goal is that a web page open in your browser cannot read the local API.

- The backend binds to `127.0.0.1`. The Rust host generates a random per-session token and passes it to the backend by environment variable.
- Every HTTP route requires `Authorization: Bearer <token>`. WebSockets authenticate with a first message. Origin and Host headers are checked, CORS uses an allow-list, and API docs are disabled.
- The webview has a restrictive Content Security Policy and minimal Tauri permissions.
- A test fails if any route is left unauthenticated.
- **Not defended:** other processes running as the same Windows user. Such a process could read the clipboard directly anyway.

## Network behavior

AURA's own processes (the desktop shell and the Python backend) connect only to loopback addresses in the tested flows.

- The test suite blocks and records any non-loopback socket or DNS lookup, and a set of tests runs real traffic against a fake Ollama server on loopback.
- `scripts/net_check.ps1` lists the sockets of the running app's process tree and flags non-loopback ones.
- The backend refuses to start if `OLLAMA_BASE_URL` is not a loopback address.
- **Limits:** the Microsoft WebView2 runtime that hosts the UI is not AURA's code. In one 45-second run it made outbound HTTPS connections to Microsoft addresses, and I did not inspect their contents. Ollama is a separate application. The Whisper model is downloaded once on first use.

## Privacy

- Clipboard text is only read when the island is expanded. There is no background polling.
- History is stored in plaintext in `%LOCALAPPDATA%\AURA HUD\clipboard.db`, protected only by your Windows user profile. There is no encryption at rest.
- With "Save clipboard history" off, nothing is saved. Clear deletes rows and scrubs the freed space, and tests confirm the text is absent from the database and write-ahead log files. This cannot guarantee removal from SSD remnants, backups or Windows file history.
- Defaults (starting values, not tuned): entries older than 30 days are deleted, and text over 10,000 characters is skipped, not truncated.
- Logs are structured JSON with a request ID per request. Tests assert that clipboard text, query strings and tokens never reach the logs.

## Development setup

Prerequisites: Windows, Python 3.13, Node.js, Rust toolchain, [Ollama](https://ollama.com).

```powershell
python -m venv venv
.\venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
ollama pull llama3.2:1b

npm install            # repo root (Tauri CLI)
cd ui; npm install; cd ..
cargo tauri dev        # starts the UI dev server and the app; the supervisor starts the backend
```

Configuration comes from environment variables or a `.env` file (see `.env.example`). In debug builds the supervisor looks for `venv\Scripts\python.exe`.

## Tests

```powershell
ruff check .
pytest -q
cargo test --manifest-path src-tauri/Cargo.toml
```

CI runs lint, backend tests, the UI build, `cargo clippy` and `cargo test` on every pull request. Backend tests mock Ollama at the HTTP transport layer and also run against a fake Ollama server over real loopback sockets. Speech-to-text is faked in most tests, and a real `tiny.en` test is skipped by default (`pytest -m stt`).

## Known limitations

- **Not packaged.** There is no installer or release yet. The PyInstaller recipe (`aura-backend.spec`) is not verified end to end.
- **Ollama is separate.** It must be installed and running, with the model pulled.
- **Voice input is not in the UI yet.** The backend supports streaming speech-to-text, but the Island has no microphone control. Speech input would use the Windows default input device.
- **The model is small.** The default 1B model can state invented facts and ignores length instructions. Replies are stateless, with no conversation memory. The intent label returned by `/api/agent/query` does not trigger any tools.
- **Fixed port and hotkey.** Port 8000 and `Ctrl+Shift+A` are not configurable.
- **Windows only.**
- **No performance measurements yet.** A reproducible benchmark (memory, startup, speech-to-text latency, end-to-end latency) is planned, and numbers will be added only once measured.
- **Frontend dev-dependency advisories.** `npm audit` reports advisories in build tooling (Vite and esbuild). They affect the dev toolchain, not the built UI, but they are unresolved.

## License

MIT